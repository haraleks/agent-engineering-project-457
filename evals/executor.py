"""Запуск одной попытки: отдельный процесс агента или отдельный контейнер.

В обоих случаях работает команда `incident-agent run`. У попытки свой каталог, в нём рабочая
копия приложения, база, журнал и временные файлы. Метки и оценки агенту не передаются.
"""

import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from incident_agent.application import store_dir
from incident_agent.models import KEYS

from .provenance import PROJECT, agent_hash, versions

GRACE_SECONDS = 15
# Токен GitHub пробному проходу не нужен, ключ получает только свой провайдер.
SECRETS = {*KEYS.values(), "GITHUB_TOKEN", "GH_TOKEN"}
# Каталоги образа, которых агент видеть не должен. Разметки в образе нет совсем.
HIDDEN = ("evals", "reports", "examples", "tests")

# Попытку остановил раннер, или агент упал. Своего результата у неё нет.
RUNNER_STOPS = {"ATTEMPT_TIMEOUT", "SUITE_TIMEOUT", "INTERRUPTED", "AGENT_CRASHED"}

_active: set[subprocess.Popen[bytes]] = set()


def _stop(process: subprocess.Popen[bytes]) -> None:
    """SIGTERM даёт агенту завершить команды приложения. docker run передаёт его контейнеру."""
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


# Поток HTTP-адаптера обрывается вместе с процессом и свой finally не выполняет.
@atexit.register
def _stop_active() -> None:
    for process in list(_active):
        _stop(process)


def _key(provider: str) -> dict[str, str]:
    name = KEYS.get(provider)
    return {name: os.environ[name]} if name and name in os.environ else {}


class ProcessExecutor:
    """Процесс на этой машине. Файлы машины агенту технически доступны."""

    name = "process"

    def check(self) -> dict[str, Any]:
        return versions()

    @contextmanager
    def command(
        self, directory: Path, value: dict[str, Any]
    ) -> Iterator[tuple[list[str], dict[str, str]]]:
        environment = {key: text for key, text in os.environ.items() if key not in SECRETS}
        environment |= _key(value["model"]["provider"])
        environment |= {
            "AGENT_VAR_DIR": str(directory / "var"),
            "APP_PNPM_STORE": str(store_dir()),
        }
        agent = str(Path(sys.executable).with_name("incident-agent"))
        yield [agent, "run", "--input", str(directory / "input.json")], environment


class DockerExecutor:
    """Новый контейнер на каждую попытку. Корпуса, разметки и других попыток в нём нет."""

    name = "docker"

    def __init__(self, image: str, version: str | None = None) -> None:
        self.image = image
        # Какой код агента ожидается в образе. По умолчанию тот, что лежит в репозитории.
        self.version = version or agent_hash()

    def check(self) -> dict[str, Any]:
        """Версии агента из самого образа. Чужой код под этим именем не запускается."""
        command = ["docker", "run", "--rm", "--network", "none", self.image]
        done = subprocess.run(
            [*command, ".venv/bin/python", "-m", "evals.provenance"],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode:
            raise RuntimeError(f"образ {self.image} не запускается: {done.stderr.strip()[-300:]}")
        found = json.loads(done.stdout)
        if found["version"] != self.version:
            raise RuntimeError(f"в образе {self.image} другая версия агента, пересоберите его")
        return found

    @contextmanager
    def command(
        self, directory: Path, value: dict[str, Any]
    ) -> Iterator[tuple[list[str], dict[str, str]]]:
        name = f"suite-{uuid4().hex[:12]}"
        key = _key(value["model"]["provider"])
        journal = directory / "var/runs"
        journal.mkdir(parents=True)
        options = ["--rm", "--init", "--name", name]
        for hidden in HIDDEN:
            options += ["--tmpfs", f"/app/{hidden}"]
        # Значение ключа берётся из окружения и в список процессов не попадает.
        options += [part for variable in key for part in ("-e", variable)]
        options += ["-v", f"{directory / 'input.json'}:/attempt/input.json:ro"]
        options += ["-v", f"{journal}:/app/var/runs"]
        url = value["repository"].get("url")
        if url and "://" not in url:
            options += ["-v", f"{(PROJECT / url).resolve()}:/app/{url}:ro"]
        agent = [".venv/bin/incident-agent", "run", "--input", "/attempt/input.json"]
        environment = {k: v for k, v in os.environ.items() if k not in SECRETS} | key
        try:
            yield ["docker", "run", *options, self.image, *agent], environment
        finally:
            subprocess.run(["docker", "rm", "--force", name], capture_output=True, check=False)


Executor = ProcessExecutor | DockerExecutor


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return value if isinstance(value, dict) else None


def _journal(directory: Path) -> list[dict[str, Any]]:
    entries = []
    for path in directory.glob("var/runs/*/journal.jsonl"):
        for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
            try:
                entries.append(json.loads(line))
            except ValueError:
                # Последняя строка могла оборваться вместе с процессом.
                continue
    return entries


def _unfinished(value: dict[str, Any], stop: str, journal: list[dict[str, Any]]) -> dict[str, Any]:
    """Запись попытки, которая не вернула результат. Она остаётся неуспехом."""
    found = {entry["action"]: entry for entry in journal if "action" in entry}
    model = value["model"]
    run = {
        "mode": "mock" if model["provider"] == "scripted" else "live",
        "model": model.get("id") or model["provider"],
        "incidentKey": found.get("start", {}).get("incidentKey"),
        "baseSha": found.get("workspace", {}).get("baseSha"),
        "stop": stop,
    }
    return {name: item for name, item in run.items() if item is not None}


def usage(run: dict[str, Any], journal: list[dict[str, Any]]) -> dict[str, Any]:
    """Расход попытки. Неизвестное значение равно None, а не нулю."""
    stages = [run[name] for name in ("investigation", "repair") if isinstance(run.get(name), dict)]
    seen = [entry for entry in journal if entry.get("action") == "model"]

    def total(name: str) -> Any:
        values = [stage.get(name) for stage in stages]
        return None if None in values else sum(values)

    complete = True
    if stages and sum(stage.get("turns") or 0 for stage in stages) >= len(seen):
        calls, tokens = total("turns"), (total("inputTokens"), total("outputTokens"))
        cost = total("costUsd")
    elif seen or run["stop"] in RUNNER_STOPS:
        calls, tokens, cost, complete = len(seen), (None, None), None, False
    else:
        # Агент остановился раньше первого обращения к модели.
        calls, tokens, cost = 0, (0, 0), 0
    return {
        "modelCalls": calls,
        # False: попытка прервана, учтены только обращения с полученным ответом.
        "complete": complete,
        "inputTokens": tokens[0],
        "outputTokens": tokens[1],
        "costUsd": cost,
    }


def execute(
    executor: Executor,
    directory: Path,
    value: dict[str, Any],
    limits: dict[str, float],
) -> dict[str, Any]:
    """Одна попытка в новом каталоге. Останавливает её по первому из `limits` (код: секунды)."""
    directory.mkdir(parents=True)
    (directory / "input.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    started = time.monotonic()
    code, limit = min(limits.items(), key=lambda item: item[1])
    stop = None
    with (
        (directory / "stdout.json").open("wb") as output,
        (directory / "stderr.log").open("wb") as errors,
        executor.command(directory, value) as (arguments, environment),
    ):
        # Своя сессия: Ctrl+C в терминале получает раннер и сам останавливает попытку.
        process = subprocess.Popen(
            arguments,
            cwd=PROJECT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=errors,
            start_new_session=True,
        )
        _active.add(process)
        try:
            while process.poll() is None:
                if time.monotonic() - started >= limit:
                    stop = code
                    break
                time.sleep(0.1)
        except KeyboardInterrupt:
            stop = "INTERRUPTED"
        finally:
            _stop(process)
            _active.discard(process)
    journal = _journal(directory)
    result = None if stop else _read(directory / "stdout.json")
    if result is None and not stop:
        # Непредвиденный сбой агента: результат остался только в его каталоге.
        saved = next(iter(directory.glob("var/runs/*/result.json")), None)
        result = _read(saved) if saved else None
    if result is None:
        result = _unfinished(value, stop or "AGENT_CRASHED", journal)
    elif "stop" not in result:
        refused = _unfinished(value, str(result.get("error")), journal)
        result = refused | {"detail": result.get("detail")}
    # Рабочая копия прерванной попытки следующим не нужна, а журнал остаётся.
    shutil.rmtree(directory / "var/work", ignore_errors=True)
    return {
        "run": result,
        "usage": usage(result, journal),
        "durationMs": round((time.monotonic() - started) * 1000),
    }
