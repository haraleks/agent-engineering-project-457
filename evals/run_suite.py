"""Команда `make suite`: случаи корпуса, повторы и бюджет."""

import argparse
import sys
from pathlib import Path
from typing import Any

from incident_agent.contracts import Refusal
from incident_agent.process import handle_termination

from .app import repository
from .candidate import build
from .cases import cases, label, suite_case
from .executor import DockerExecutor, ProcessExecutor
from .suite import load, suite
from .suite_report import report

# Случаи boundary успеха не имеют, их проверяет `make corpus-check`.
MEASURED = ("repair", "refuse")


def choose(split: str, names: list[str]) -> list[dict[str, Any]]:
    local = {
        case["id"]: case
        for case in cases(split)
        if case["unit"] == "attempt" and case["mode"] == "local"
    }
    if not names:
        return [case for name, case in local.items() if label(name)["kind"] in MEASURED]
    for name in names:
        if name not in local or label(name)["kind"] == "boundary":
            sys.exit(f"{name}: такого случая для suite нет в части {split}")
    return [local[name] for name in names]


def _progress(row: dict[str, Any]) -> None:
    grade = row["grade"]
    outcome = "успех" if grade["success"] else ", ".join(grade["reasons"])
    seconds = row["durationMs"] / 1000
    print(f"{row['caseId']} #{row['repeat']} {row['run']['stop']} {seconds:.0f} с: {outcome}")
    sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="показать отчёт готового каталога и выйти")
    parser.add_argument("--case", action="append", default=[], help="id случая, можно несколько")
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--max-attempts", type=int)
    parser.add_argument("--max-model-calls", type=int)
    parser.add_argument("--max-minutes", type=float)
    parser.add_argument("--attempt-minutes", type=float, default=30)
    parser.add_argument("--image", help="запускать попытки в контейнерах этого образа")
    parser.add_argument("--candidate", help="версия из evals/experiments, образ соберётся сам")
    options = parser.parse_args()
    if options.report:
        print(report(load(options.report)))
        return

    chosen = choose(options.split, options.case)
    live = any("candidate" not in case for case in chosen)
    if live and options.max_attempts is None:
        parser.error("для платной модели задайте --max-attempts")
    if live and not (options.image or options.candidate):
        parser.error("для настоящей модели нужен --image: в процессе ей доступна разметка")
    for case in chosen:
        repository(case["repository"])
    body = {
        "cases": [suite_case(case) for case in chosen],
        "repeats": options.repeats,
        "maxAttempts": options.max_attempts,
        "maxModelCalls": options.max_model_calls,
        "maxDurationMs": round(options.max_minutes * 60_000) if options.max_minutes else None,
        "attemptTimeoutMs": round(options.attempt_minutes * 60_000),
    }
    handle_termination()
    try:
        if options.candidate:
            executor = DockerExecutor(*build(options.candidate))
        else:
            executor = DockerExecutor(options.image) if options.image else ProcessExecutor()
        result = suite(body, executor, _progress, options.candidate)
    except (Refusal, RuntimeError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit("остановлено до записи попытки, частичный отчёт сохранён")
    print(f"{result['stop']}: var/evals/suites/{result['suiteId']}/report.md")


if __name__ == "__main__":
    main()
