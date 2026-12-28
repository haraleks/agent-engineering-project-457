"""Операция suite: случаи и повторы, отдельная попытка на каждый, независимая оценка, бюджет."""

import copy
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import Field

from incident_agent.contracts import Config, Contract, Refusal, RunInput, digest, parse, parse_event
from incident_agent.journal import write_atomically
from incident_agent.models import check_model, mode_of

from .app import var_dir
from .executor import Executor, ProcessExecutor, execute
from .grade import grade
from .provenance import commit, grader_hash
from .replay import replay
from .suite_report import report

ATTEMPT_TIMEOUT_MS = 1_800_000


class Case(Contract):
    id: str = Field(min_length=1)
    input: dict[str, Any]
    label: dict[str, Any]
    # Запросы для повтора патча. Без них оценка строится только по записям запуска.
    behavior: list[dict[str, Any]] | None = None


class SuiteInput(Contract):
    cases: list[Case] = Field(min_length=1)
    repeats: int = Field(1, ge=1)
    max_attempts: int | None = Field(None, ge=0)
    # Пустое значение: предел не задан.
    max_model_calls: int | None = Field(None, ge=0)
    max_duration_ms: int | None = Field(None, ge=0)
    attempt_timeout_ms: int = Field(ATTEMPT_TIMEOUT_MS, ge=1)


def _attempt_input(case: Case) -> dict[str, Any]:
    """Вход агента: всегда пробный проход и без общего состояния. Метки здесь нет."""
    if case.label.get("expected") == "pr" or case.input.get("dryRun") is False:
        raise Refusal("LIVE_RUN_SEPARATE", f"{case.id}: suite запускает только dryRun")
    value = {**copy.deepcopy(case.input), "dryRun": True}
    value.pop("statePath", None)
    value.pop("phase", None)
    request = parse(RunInput, value)
    parse_event(request.event)
    if request.model is None:
        raise Refusal("INVALID_INPUT", f"{case.id}: model is required")
    check_model(request.model)
    return value


def _config_hash(inputs: dict[str, dict[str, Any]]) -> str:
    """Равен configHash запусков, если конфигурация у всех случаев одна."""
    found = {
        name: digest(parse(Config, value.get("config") or {}).model_dump(by_alias=True))
        for name, value in inputs.items()
    }
    hashes = set(found.values())
    return hashes.pop() if len(hashes) == 1 else digest(found)


def _corpus_hash(inputs: dict[str, dict[str, Any]]) -> str:
    """Что исследует агент. Модель и конфигурация это предмет эксперимента, они сюда не входят."""
    skipped = {"model", "config", "github", "dryRun"}
    return digest(
        [
            {"id": name, **{key: value[key] for key in sorted(value.keys() - skipped)}}
            for name, value in sorted(inputs.items())
        ]
    )


def _labels_hash(cases: list[Case]) -> str:
    return digest(
        [
            {"id": case.id, "label": case.label, "behavior": case.behavior}
            for case in sorted(cases, key=lambda case: case.id)
        ]
    )


def measure(cases: list[dict[str, Any]]) -> dict[str, str]:
    """Версии корпуса, разметки и грейдера, которые прогон этих случаев получил бы сейчас."""
    parsed = [parse(Case, case) for case in cases]
    return {
        "corpusHash": _corpus_hash({case.id: case.input | {"dryRun": True} for case in parsed}),
        "labelsHash": _labels_hash(parsed),
        "graderHash": grader_hash(),
    }


def _joined(values: set[str]) -> str:
    return ", ".join(sorted(values))


def assess(
    run: dict[str, Any], label: dict[str, Any], behavior: list[dict[str, Any]] | None
) -> dict[str, Any]:
    """Повтор нужен, только если записи запуска выглядят успешными."""
    result = grade(run, label)
    if not result["success"] or behavior is None:
        return {**result, "layers": ["records"]}
    interrupted = False
    try:
        extra = replay(run, behavior)
        return {**grade(run, label, extra), "layers": ["records", "replay"]}
    except KeyboardInterrupt:
        interrupted, problem = True, "остановлен раннером"
    except Exception as error:
        problem = type(error).__name__
    # Непроверенный результат успехом не считается, но и на агента этот сбой не списывается.
    failed = grade(run, label, {"behavior": [f"повтор патча не завершён: {problem}"]})
    return {**failed, "layers": ["records"], "graderError": True, "interrupted": interrupted}


class Suite:
    def __init__(self, request: SuiteInput, executor: Executor, directory: Path) -> None:
        self.request = request
        self.executor = executor
        self.directory = directory
        self.started = time.monotonic()
        ids = [case.id for case in request.cases]
        if len(set(ids)) != len(ids):
            raise Refusal("INVALID_INPUT", "cases: id must be unique")
        self.inputs = {case.id: _attempt_input(case) for case in request.cases}
        for case in request.cases:
            grade({}, case.label)
        models = [parse(RunInput, value).model for value in self.inputs.values()]
        # Сначала все случаи по разу: остановка по бюджету не оставит часть случаев без попыток.
        self.queue = [
            (index, case, repeat)
            for repeat in range(request.repeats)
            for index, case in enumerate(request.cases)
        ]
        self.used_calls = 0
        self.state: dict[str, Any] = {
            "suiteId": directory.name,
            "startedAt": datetime.now(UTC).isoformat(timespec="seconds"),
            # Настоящие значения даёт исполнитель: в образе кандидата они другие.
            "version": None,
            "candidate": None,
            "commit": commit(),
            "mode": _joined({mode_of(model) for model in models}),
            "model": _joined({model.id or model.provider for model in models}),
            "configHash": _config_hash(self.inputs),
            "toolsHash": None,
            "corpusHash": _corpus_hash(self.inputs),
            "labelsHash": _labels_hash(request.cases),
            "graderHash": grader_hash(),
            "executor": executor.name,
            "applications": {
                name: value["repository"].get("ref") or value["event"]["release"]
                for name, value in self.inputs.items()
            },
            "budget": {
                "planned": len(self.queue),
                "maxAttempts": request.max_attempts,
                "maxModelCalls": request.max_model_calls,
                "maxDurationMs": request.max_duration_ms,
                "attemptTimeoutMs": request.attempt_timeout_ms,
            },
            "rows": [],
            # Попытка, которая началась, но ещё не записана. После падения раннера она видна.
            "current": None,
            "stop": None,
        }

    def _left_ms(self) -> float | None:
        if self.request.max_duration_ms is None:
            return None
        return self.request.max_duration_ms - (time.monotonic() - self.started) * 1000

    def _next_stop(self) -> str | None:
        """Причина не начинать следующую попытку. None означает, что её можно начать."""
        done, limits = len(self.state["rows"]), self.request
        if done == len(self.queue):
            return "COMPLETE"
        if limits.max_attempts is not None and done >= limits.max_attempts:
            return "ATTEMPT_BUDGET"
        if limits.max_model_calls is not None:
            # Попытка с урезанным лимитом была бы другой конфигурацией. Поэтому она начинается,
            # только если остатка хватает на весь её лимит, и общий предел не превышается.
            case = self.queue[done][1]
            config = parse(Config, self.inputs[case.id].get("config") or {})
            if limits.max_model_calls - self.used_calls < config.max_model_calls:
                return "MODEL_BUDGET"
        left = self._left_ms()
        return "TIME_BUDGET" if left is not None and left <= 0 else None

    def _save(self) -> dict[str, Any]:
        self.state["durationMs"] = round((time.monotonic() - self.started) * 1000)
        write_atomically(self.directory / "suite.json", self.state)
        text = report(self.state)
        (self.directory / "report.md").write_text(text, encoding="utf-8")
        return copy.deepcopy(self.state)

    def _attempt(self) -> dict[str, Any]:
        index, case, repeat = self.queue[len(self.state["rows"])]
        # Имя каталога не называет случай: агент может увидеть свой путь.
        name = f"{index:02d}-{repeat}"
        self.state["current"] = {
            "caseId": case.id,
            "repeat": repeat,
            "directory": f"attempts/{name}",
            "startedAt": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self._save()
        directory = self.directory / "attempts" / name
        limits = {"ATTEMPT_TIMEOUT": self.request.attempt_timeout_ms / 1000}
        left = self._left_ms()
        if left is not None:
            limits["SUITE_TIMEOUT"] = max(left, 0) / 1000
        done = execute(self.executor, directory, self.inputs[case.id], limits)
        # Результат платной попытки сохраняется до оценки: оценку можно повторить.
        write_atomically(directory / "run.json", done["run"])
        spent = done["usage"]
        # У прерванной попытки последний запрос мог уйти, но не попасть в журнал.
        self.used_calls += spent["modelCalls"] + (0 if spent["complete"] else 1)
        grade_ = assess(done["run"], case.label, case.behavior)
        return {**self.state["current"], **done, "grade": grade_}

    def run(self, progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        stop = self._next_stop()
        saved = None
        while stop is None:
            row = self._attempt()
            self.state["rows"].append(row)
            self.state["current"] = None
            interrupted = row["run"]["stop"] == "INTERRUPTED" or row["grade"].get("interrupted")
            stop = "INTERRUPTED" if interrupted else self._next_stop()
            self.state["stop"] = stop
            saved = self._save()
            if progress:
                progress(row)
        if saved is None:
            self.state["stop"] = stop
            saved = self._save()
        return {**saved, "checkpoint": saved}


def suite(
    body: Any,
    executor: Executor | None = None,
    progress: Callable[[dict[str, Any]], None] | None = None,
    candidate: str | None = None,
) -> dict[str, Any]:
    request = parse(SuiteInput, body)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    directory = var_dir() / "suites" / f"{stamp}-{uuid4().hex[:6]}"
    prepared = Suite(request, executor or ProcessExecutor(), directory)
    prepared.state |= prepared.executor.check()
    prepared.state["candidate"] = candidate
    directory.mkdir(parents=True)
    return prepared.run(progress)


def load(path: Path) -> dict[str, Any]:
    return json.loads((path / "suite.json").read_text(encoding="utf-8"))
