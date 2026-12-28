"""Случаи корпуса и вход агента. Разметка читается отдельно и во вход не попадает."""

import json
from pathlib import Path
from typing import Any

from incident_agent.incidents import incident_key

from .app import CORPUS, ROOT, versions

LABELS = ROOT / "labels"
MODEL = {"provider": "anthropic", "id": "claude-opus-5-5"}
GITHUB = {"repository": "haraleks/incident-lab", "base": "main"}


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def cases(split: str | None = None) -> list[dict[str, Any]]:
    """Все случаи или одна часть: dev для настройки, holdout для итоговой проверки."""
    found = _read(CORPUS / "cases.json")
    if split is None:
        return found
    families = _read(ROOT / "split.json")[split]
    return [case for case in found if case["family"] in families]


def records(recording: str, file: str = "events") -> list[dict[str, Any]]:
    path = CORPUS / "recordings" / recording / f"{file}.jsonl"
    # Не splitlines: он разрезал бы строку и по U+2028, который внутри JSON допустим.
    return [json.loads(line) for line in path.read_text("utf-8").split("\n") if line]


def events(case: dict[str, Any]) -> list[dict[str, Any]]:
    """События случая в том порядке, в котором их получает агент, вместе с повторами."""
    return [
        next(event for event in records(recording) if event["event_id"] == event_id)
        for recording, event_id in case["events"]
    ]


def candidate_files(name: str) -> dict[str, str]:
    root = CORPUS / "candidates" / name
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def scripted_model(
    event: dict[str, Any], files: dict[str, str], source: str, **changes: Any
) -> dict[str, Any]:
    """Скриптовая модель: читает событие и один файл, записывает files и отдаёт отчёт."""
    report = {
        "incidentKey": incident_key(event),
        "title": "Готовый кандидат",
        "facts": [{"claim": "Запрос упал.", "refs": [f"event:{event['event_id']}"]}],
        "hypotheses": [],
        "questions": [],
        "action": "Проверить кандидата.",
        "decision": "repair",
        **changes,
    }

    def call(tool: str, **arguments: Any) -> dict[str, Any]:
        return {"id": tool, "name": tool, "arguments": arguments}

    # Отчёт без прочитанного исходника агент не принимает.
    reads = [call("read_event"), call("read_file", path=source, **{"from": 1, "to": 5})]
    writes = [call("write_file", path=path, content=content) for path, content in files.items()]
    return {
        "provider": "scripted",
        "replies": [{"calls": reads}, {"report": report}, {"calls": writes}, {"report": report}],
    }


def run_input(case: dict[str, Any], model: dict[str, Any] | None = None) -> dict[str, Any]:
    """Вход одной попытки. Репозиторий версии должен быть подготовлен заранее."""
    if case["unit"] != "attempt":
        raise ValueError(f"{case['id']}: это не попытка исправления")
    event = events(case)[-1]
    local = case["mode"] == "local"
    # Путь относительный, чтобы inputHash не зависел от машины. Команды запускаются из корня.
    path = f"var/evals/app/{versions()[case['repository']]['sha']}"
    value = {
        "repository": {
            "url": path if local else f"https://github.com/{GITHUB['repository']}",
            "ref": event["release"],
        },
        "event": event,
        "model": model or MODEL,
        "config": case.get("config", {}),
        "dryRun": local,
    }
    if "candidate" in case:
        files = candidate_files(case["candidate"])
        source = next(path for path in files if path.startswith("src/"))
        value["model"] = scripted_model(event, files, source)
    return value if local else {**value, "github": GITHUB}


def label(case_id: str) -> dict[str, Any]:
    return _read(LABELS / f"{case_id}.json")


def suite_case(case: dict[str, Any]) -> dict[str, Any]:
    """Случай операции suite. Метку получает измеритель, агенту передаётся только input."""
    known = label(case["id"])
    value = {"id": case["id"], "input": run_input(case), "label": known["label"]}
    return value | ({"behavior": known["behavior"]} if "behavior" in known else {})
