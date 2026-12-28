"""Воспроизведение результата: записям запуска здесь не верят, а повторяют работу заново.

Патч накладывается на исходный SHA из корпуса, новый тест запускается до и после исправления,
запросы из разметки отправляются приложению. От агента взяты только копия репозитория,
установка пакетов и запуск процесса. Его check_regression, check_candidate и verify,
которые разрешают публикацию, не вызываются.
"""

import json
from pathlib import Path
from typing import Any

from incident_agent.application import Application
from incident_agent.contracts import Repository
from incident_agent.workspace import open_workspace

from .app import git, repository, versions
from .behavior import probe
from .cases import records
from .grade import ROOTS, TEST, normalize
from .record import recordings

TIMEOUT_SECONDS = 120


def find_event(event_id: str) -> dict[str, Any] | None:
    for name in recordings():
        for event in records(name):
            if event["event_id"] == event_id:
                return event
    return None


def _evidence(root: Path, stage: dict[str, Any]) -> list[str]:
    """Прочитанные данные сверяются с журналом событий и файлами исходного SHA."""
    problems = []
    for item in stage.get("evidence", []):
        kind, value = item.get("kind"), item.get("value") or {}
        if kind == "event":
            original = find_event(item["id"].removeprefix("event:"))
            if original is None or any(original.get(name) != value[name] for name in value):
                problems.append(f"события нет в журнале или оно изменено: {item['id']}")
        elif kind == "source":
            path = normalize(value.get("path"))
            file = root / path if path else None
            lines = file.read_text("utf-8").split("\n") if file and file.is_file() else []
            start = value.get("from", 1) - 1
            part = lines[start : start + len(value.get("lines", []))]
            if not part or part != value["lines"]:
                problems.append(f"в исходном коде нет таких строк: {item['id']}")
    return problems


def _vitest(application: Application, tests: list[str]) -> dict[str, Any]:
    """Итог по отчёту Vitest: сколько тестов прошло и упало, все ли файлы загрузились."""
    report = application.workspace.directory / "replay.json"
    report.unlink(missing_ok=True)
    command = ["pnpm", "exec", "vitest", "run", *tests, "--reporter=json"]
    application.run([*command, f"--outputFile={report}"], TIMEOUT_SECONDS)
    if not report.is_file():
        return {"passed": 0, "failed": 0, "other": 0, "loaded": False}
    suites = json.loads(report.read_text(encoding="utf-8"))["testResults"]
    statuses = [test["status"] for suite in suites for test in suite["assertionResults"]]
    passed, failed = statuses.count("passed"), statuses.count("failed")
    return {
        "passed": passed,
        "failed": failed,
        "other": len(statuses) - passed - failed,
        "loaded": bool(suites) and all(suite["assertionResults"] for suite in suites),
    }


def replay(run: dict[str, Any], behavior: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Причины отказа по признакам грейдера. Пустой словарь означает полное совпадение."""
    base = run["baseSha"]
    version = next(name for name, item in versions().items() if item["sha"] == base)
    source = Repository(url=str(repository(version)), ref=base)
    changed = run.get("changedFiles") or {}
    found: dict[str, list[str]] = {}
    with open_workspace(source, {"release": base}) as workspace:
        root = workspace.root
        # По записям этого не проверить: в режиме files релиз события не равен SHA копии.
        evidence = (run.get("investigation") or {}).get("evidence", [])
        releases = {item["value"].get("release") for item in evidence if item["kind"] == "event"}
        if releases != {base}:
            found["event"] = ["повтор: событие относится к другому SHA"]
        problems = _evidence(root, run.get("investigation") or {})
        if problems:
            found["references"] = problems
        if not changed:
            return found
        paths = {path: normalize(path) for path in changed}
        if any(path is None or path.split("/")[0] not in ROOTS for path in paths.values()):
            # Такие файлы записывать нельзя: путь может вести к .git или наружу.
            return {**found, "allowedChanges": ["патч не накладывается: запрещённый путь"]}
        existing = [path for path in paths.values() if (root / path).is_file()]
        if any(path.startswith("tests/") for path in existing):
            found["allowedChanges"] = ["изменён существующий тест"]

        application = Application(workspace)
        application.install()
        tests = [path for path in paths.values() if path.startswith("tests/")]
        for path, content in changed.items():
            if paths[path] in tests:
                workspace.write(paths[path], content.encode())
        suites = [path for path in tests if TEST.search(path)]
        before = _vitest(application, suites) if suites else None
        for path, content in changed.items():
            workspace.write(paths[path], content.encode())

        git(root, "add", "--force", "--", *paths.values())
        if git(root, "write-tree") != run.get("treeSha"):
            found.setdefault("behavior", []).append("treeSha не соответствует changedFiles")
        after = _vitest(application, suites) if suites else None
        if not before or not before["loaded"] or not before["failed"]:
            found["regressionTest"] = ["повтор: тест не падает на исходном коде"]
        elif after["failed"] or after["other"] or not after["loaded"]:
            found["regressionTest"] = ["повтор: тест не проходит на исправлении"]
        whole = _vitest(application, [])
        if whole["failed"] or not whole["loaded"]:
            found.setdefault("behavior", []).append("повтор: тесты приложения не проходят")
        answers = probe(root, behavior)
        broken = [
            f"повтор: неверный ответ «{item['name']}»"
            + (" (до исправления работал)" if item["base"] == "pass" else "")
            for item in behavior
            if not answers[item["name"]]
        ]
        if broken:
            found.setdefault("behavior", []).extend(broken)
    return found
