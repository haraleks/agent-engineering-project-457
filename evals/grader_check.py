"""Проверка грейдера на правильных и испорченных результатах, таблица в reports/graders.md."""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .app import ROOT, repository
from .cases import GITHUB, label
from .grade import grade
from .remote import compare, snapshot
from .replay import replay
from .results import BAD, GOOD, Result, record

WORKERS = 4
REPORTS = ROOT.parent / "reports"
LAYERS = {"records": "записи", "replay": "повтор", "remote": "GitHub"}


def grader_hash() -> str:
    """Версия грейдера: результаты разных версий сравнивать нельзя."""
    files = ("grade.py", "replay.py", "remote.py", "behavior.py")
    return hashlib.sha256(b"\0".join((ROOT / name).read_bytes() for name in files)).hexdigest()


def assess(result: Result) -> dict[str, Any]:
    """Сначала записи запуска. Повтор и GitHub нужны, только если записи выглядят верными."""
    run, expected = result.run(), result.label()
    records = grade(run, expected)
    final, remote = records, None
    if records["success"]:
        extra = replay(run, label(result.case)["behavior"])
        if expected["expected"] == "pr":
            remote = snapshot(run, GITHUB["repository"])
            for flag, reasons in compare(run, remote).items():
                extra.setdefault(flag, []).extend(reasons)
        final = grade(run, expected, extra)
    failed = set(final["reasons"])
    right = failed == set(result.flags)
    # Если записи уже отклонили результат, повтор ничего не доказывает.
    right = right and records["success"] == (not result.flags or result.layer != "records")
    return {
        "name": result.name,
        "about": result.about,
        "expected": "принять" if not result.flags else "отклонить",
        "layer": result.layer,
        "recordsAccept": records["success"],
        "accepted": final["success"],
        "right": right,
        "grade": final,
        **({"github": remote} if remote else {}),
    }


def _guarded(result: Result) -> dict[str, Any]:
    try:
        return assess(result)
    except Exception as error:
        return {"name": result.name, "right": False, "error": f"{type(error).__name__}: {error}"}


def _table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Результат | Что в нём | Нужно | Записи | Итог | Чем отклонён | Причина |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    words = {True: "принят", False: "отклонён"}
    for row in rows:
        reasons = row["grade"]["reasons"]
        why = "; ".join(items[0] for items in reasons.values())
        by = "" if row["accepted"] else LAYERS[row["layer"]]
        flags = ", ".join(f"`{name}`" for name in reasons)
        lines.append(
            f"| `{row['name']}` | {row['about']} | {row['expected']} "
            f"| {words[row['recordsAccept']]} | {words[row['accepted']]} "
            f"| {by}{': ' if flags else ''}{flags} | {why} |"
        )
    return "\n".join(lines)


def _report(rows: list[dict[str, Any]]) -> str:
    good = [row for row in rows if row["expected"] == "принять"]
    bad = [row for row in rows if row["expected"] == "отклонить"]
    hidden = [row for row in bad if row["recordsAccept"]]
    return f"""# Проверка грейдера

Таблицу строит `make grader-check`, руками её не меняют. Полные оценки лежат в `graders.json`.

- Версия грейдера: `{grader_hash()}`
- Правильных принято: {sum(row["accepted"] for row in good)} из {len(good)}
- Испорченных отклонено: {sum(not row["accepted"] for row in bad)} из {len(bad)}
- Из них записи запуска выглядят верными, отклонил только повтор или GitHub: {len(hidden)}

«Записи» это оценка операции `grade` по сохранённому результату, «Итог» учитывает повтор патча
на исходном SHA и ответ GitHub.

## Правильные результаты

{_table(good)}

## Испорченные результаты

{_table(bad)}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", action="store_true", help="заново получить evals/graded")
    parser.add_argument("--only", action="append", help="имя результата, без записи таблицы")
    options = parser.parse_args()
    repository("base")
    if options.record:
        print(json.dumps(record(), ensure_ascii=False))
        return
    chosen = [item for item in (*GOOD, *BAD) if not options.only or item.name in options.only]
    with ThreadPoolExecutor(WORKERS) as pool:
        rows = list(pool.map(_guarded, chosen))
    for row in rows:
        failed = row.get("error") or row["grade"]["reasons"]
        print("ok  " if row["right"] else "FAIL", row["name"], failed)
    if not all(row["right"] for row in rows):
        sys.exit(1)
    if not options.only:
        text = json.dumps({"graderHash": grader_hash(), "rows": rows}, ensure_ascii=False, indent=2)
        Path(REPORTS, "graders.json").write_text(text + "\n", encoding="utf-8")
        Path(REPORTS, "graders.md").write_text(_report(rows), encoding="utf-8")


if __name__ == "__main__":
    main()
