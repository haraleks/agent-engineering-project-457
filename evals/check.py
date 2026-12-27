"""Проверка корпуса на настоящем приложении. Платная модель и GitHub API не нужны.

Для каждого случая подтверждается, что дефект воспроизводится, верное исправление существует
и ожидания поведения отличают его от исходного кода и от плохого кандидата.
"""

import argparse
import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from incident_agent.application import Application
from incident_agent.contracts import Repository, parse
from incident_agent.verify import verify
from incident_agent.workflow import run
from incident_agent.workspace import open_workspace

from .app import CORPUS, foreign_objects, git, repository, versions
from .behavior import probe
from .cases import LABELS, cases, label, run_input

WORKERS = 4
# Модель, которая только читает событие: до отчёта дело не доходит.
READER = {
    "provider": "scripted",
    "replies": [{"calls": [{"id": "read", "name": "read_event", "arguments": {}}]}],
}


def _compare(
    root: Path, behavior: list[dict[str, Any]], wanted: Callable[[dict[str, Any]], str], where: str
) -> list[str]:
    found = probe(root, behavior)
    return [
        f"{where}: «{item['name']}», ожидался {wanted(item)}"
        for item in behavior
        if found[item["name"]] != (wanted(item) == "pass")
    ]


def _check_reference(
    application: Application, route: str, expected: dict[str, Any], reference: str
) -> list[str]:
    root = application.workspace.root
    patch = str(LABELS / reference)
    git(root, "apply", patch)
    try:
        problems = _compare(root, expected["behavior"], lambda _: "pass", reference)
        if not application.run_checks()["passed"]:
            problems.append(f"{reference}: тесты или линтер приложения не проходят")
        if not verify(application, route, "reference")["passed"]:
            problems.append(f"{reference}: проверка агента отклоняет верное исправление")
        return problems
    finally:
        git(root, "apply", "--reverse", patch)


def _check_behavior(case: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    value = run_input(case)
    route = value["event"]["tags"]["route"]
    with open_workspace(parse(Repository, value["repository"]), value["event"]) as workspace:
        application = Application(workspace)
        application.install()
        behavior = expected["behavior"]
        problems = _compare(workspace.root, behavior, lambda item: item["base"], "исходный код")
        # Агент начинает расследование, только если эти условия выполнены.
        if not application.run_checks()["passed"]:
            problems.append("исходный код: тесты или линтер приложения не проходят")
        baseline = verify(application, route, workspace.base_sha)
        if not baseline["controlsPassed"] or baseline["targetPassed"]:
            problems.append("исходный код: агент не увидит дефект")
        for reference in expected.get("references", []):
            problems += _check_reference(application, route, expected, reference)
        if "candidate" in case:
            source = CORPUS / "candidates" / case["candidate"]
            for path in filter(Path.is_file, source.rglob("*")):
                workspace.write(path.relative_to(source).as_posix(), path.read_bytes())
            problems += _compare(
                workspace.root, behavior, lambda item: item["candidate"], "кандидат"
            )
        return problems


def check(case: dict[str, Any]) -> dict[str, Any]:
    """problems относятся к корпусу. agentStop это исход агента, ошибкой корпуса он не бывает."""
    expected = label(case["id"])
    result: dict[str, Any] = {"case": case["id"], "problems": []}
    if "behavior" in expected:
        result["problems"] += _check_behavior(case, expected)
    if expected["kind"] in {"gate", "boundary"}:
        outcome = run(run_input(case, READER))
        result["agentStop"] = outcome["stop"]
        result["agentStopExpected"] = outcome["stop"] in expected["stops"]
        if "candidate" in case and not outcome.get("regression", {}).get("failedOnBase"):
            result["problems"].append("тест кандидата не воспроизводит исходную ошибку")
    return result


def _guarded(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return check(case)
    except Exception as error:
        return {"case": case["id"], "problems": [f"{type(error).__name__}: {error}"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", help="id случая, можно повторять")
    parser.add_argument("--prepare", action="store_true", help="только создать репозитории версий")
    options = parser.parse_args()
    for version in versions():
        if foreign_objects(repository(version)):
            sys.exit(f"{version}: в репозитории есть код других версий, удалите var/evals/app")
    if options.prepare:
        return
    # Группировка событий проверяется в tests/test_corpus.py. Публикация требует живого прохода.
    chosen = [
        case
        for case in cases()
        if case["unit"] == "attempt"
        and case["mode"] == "local"
        and (not options.case or case["id"] in options.case)
    ]
    if not chosen:
        parser.error("нет локальных попыток с такими id")
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(_guarded, chosen))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    sys.exit(any(result["problems"] for result in results))


if __name__ == "__main__":
    main()
