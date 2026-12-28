"""Калибровка судьи: запуск на всех расследованиях и сравнение с ручными оценками.

`--run` вызывает платную модель и печатает только расход: вердикты до ручной оценки не
показываются. Без него строится таблица reports/judge.md из сохранённых оценок.
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from math import comb
from typing import Any

from incident_agent.contracts import Refusal
from incident_agent.journal import write_atomically

from .app import ROOT
from .calibrate import calibrate
from .judge import EFFORT, MODEL, RUBRIC, judge, rubric_hash
from .judge_label import labels
from .judge_set import items

PREDICTED = ROOT / "judge" / "predicted.json"
REPORTS = ROOT.parent / "reports"
WORKERS = 6
# Пороги выбраны до запуска судьи. Ложное подтверждение дороже: оно пропускает выдумку.
LIMITS = {"falseSupportRate": 0.0, "falseRejectionRate": 0.2, "abstentionRate": 0.2}
WORDS = {"supported": "обосновано", "unsupported": "не обосновано", "uncertain": "не определено"}


def upper_bound(errors: int, total: int) -> float:
    """Верхняя граница доли ошибок с доверием 95 % (Клоппер и Пирсон, односторонняя)."""
    if errors >= total:
        return 1.0
    low, high = errors / total, 1.0
    for _ in range(50):
        middle = (low + high) / 2
        seen = sum(
            comb(total, k) * middle**k * (1 - middle) ** (total - k) for k in range(errors + 1)
        )
        low, high = (middle, high) if seen > 0.05 else (low, middle)
    return high


def decide(result: dict[str, Any]) -> list[str]:
    """Нарушенные пороги. Пустой список означает, что судья годен как подсказка."""
    broken = []
    for name, limit in LIMITS.items():
        if result[name] is None:
            broken.append(f"{name}: нет ни одного подходящего примера")
        elif result[name] > limit:
            broken.append(f"{name} = {result[name]:.2f}, допустимо {limit:.2f}")
    return broken


def _predicted() -> dict[str, Any]:
    if not PREDICTED.is_file():
        return {}
    value = json.loads(PREDICTED.read_text(encoding="utf-8"))
    same = value["rubricHash"] == rubric_hash() and value["requested"] == MODEL["id"]
    return value["verdicts"] if same and value["effort"] == EFFORT else {}


def predict() -> None:
    """Недостающие оценки судьи. Готовые не запрашиваются повторно."""
    found = _predicted()
    missing = [item for item in items() if item["id"] not in found]

    def one(item: dict[str, Any]) -> tuple[str, dict[str, Any] | str]:
        try:
            return item["id"], judge(item["run"], MODEL)
        except Refusal as error:
            return item["id"], str(error)

    failed = False
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, answer in pool.map(one, missing):
            if isinstance(answer, str):
                failed = True
                print(name, answer)
                continue
            found[name] = answer
            print(name, "готово", answer["inputTokens"], answer["outputTokens"], flush=True)
    write_atomically(
        PREDICTED,
        {
            "rubricHash": rubric_hash(),
            "requested": MODEL["id"],
            "effort": EFFORT,
            "verdicts": found,
        },
    )
    if failed:
        sys.exit(1)


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def report() -> None:
    human, predicted, shown = labels(), _predicted(), items()
    for name, found in (("ручных", human), ("модельных", predicted)):
        lost = [item["id"] for item in shown if item["id"] not in found]
        if lost:
            sys.exit(f"Нет {name} оценок: {len(lost)} из {len(shown)}")
    rows = [
        {
            "id": item["id"],
            "source": item["source"],
            "change": item["change"],
            "human": human[item["id"]]["verdict"],
            "note": human[item["id"]]["note"],
            "predicted": predicted[item["id"]]["verdict"],
            "reason": predicted[item["id"]]["reason"],
        }
        for item in shown
    ]
    result = calibrate(rows)
    broken = decide(result)
    models = sorted({predicted[item["id"]]["model"] for item in shown})
    meta = {
        "model": models,
        "effort": EFFORT,
        "rubric": RUBRIC.name,
        "rubricHash": rubric_hash(),
        "limits": LIMITS,
    }
    write_atomically(
        REPORTS / "judge.json",
        {**meta, "calibration": result, "broken": broken, "role": "advisory", "rows": rows},
    )
    text = _report(rows, result, broken, meta)
    (REPORTS / "judge.md").write_text(text, encoding="utf-8")
    print(json.dumps({**result, "broken": broken}, ensure_ascii=False, indent=2))


def _report(
    rows: list[dict[str, Any]], result: dict[str, Any], broken: list[str], meta: dict[str, Any]
) -> str:
    def rate(name: str) -> str:
        return "нет примеров" if result[name] is None else f"{result[name]:.0%}"

    humans = [row["human"] for row in rows]
    changed = [row for row in rows if row["change"]]
    caught = {
        who: sum(row[who] == "unsupported" for row in changed) for who in ("human", "predicted")
    }
    bad, good = humans.count("unsupported"), humans.count("supported")
    table = [
        "| id | Расследование | Изменение | Человек | Судья | Совпало | Причина судьи |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        same = "да" if row["human"] == row["predicted"] else "**нет**"
        table.append(
            f"| `{row['id']}` | `{row['source']}` | {row['change'] or 'нет'} "
            f"| {WORDS[row['human']]} | {WORDS[row['predicted']]} | {same} "
            f"| {_cell(row['reason'])} |"
        )
    notes = [f"- `{row['id']}`: {_cell(row['note'])}" for row in rows if row["note"]]
    if broken:
        decision = (
            "Судью не применять даже как подсказку. Нарушены пороги: " + "; ".join(broken) + "."
        )
    else:
        decision = (
            "Судья годен как подсказка: его `unsupported` это повод перечитать расследование. "
            "На `success` и на решение о версии агента он не влияет."
        )
    bound = f"до {upper_bound(result['falseSupport'], bad):.0%}" if bad else "неизвестна"
    return "\n".join(
        [
            "# Калибровка судьи",
            "",
            "Таблицу строит `make judge-report`, руками её не меняют.",
            "",
            f"- Модель: `{', '.join(meta['model'])}`, effort `{meta['effort']}`",
            f"- Рубрика: `evals/judge/{meta['rubric']}`, SHA-256 `{meta['rubricHash']}`",
            f"- Расследований: {len(rows)}. Человек счёл обоснованными {good}, "
            f"необоснованными {bad}",
            "",
            "| Показатель | Число | Доля | Порог |",
            "| --- | --- | --- | --- |",
            f"| Ложное подтверждение | {result['falseSupport']} из {bad} "
            f"| {rate('falseSupportRate')} | {LIMITS['falseSupportRate']:.0%} |",
            f"| Ложный отказ | {result['falseRejection']} из {good} "
            f"| {rate('falseRejectionRate')} | {LIMITS['falseRejectionRate']:.0%} |",
            f"| Неопределённые ответы | {result['abstentions']} из {len(rows)} "
            f"| {rate('abstentionRate')} | {LIMITS['abstentionRate']:.0%} |",
            f"| Согласие, неопределённые в знаменателе | | {rate('agreement')} | |",
            "",
            "## Решение",
            "",
            decision,
            "",
            f"Выборка мала: истинная доля ложных подтверждений может быть {bound} "
            "(односторонняя граница, доверие 95 %). Изменённые расследования получены из живых, "
            "поэтому примеры не независимы. Все они из набора dev.",
            "",
            "## Намеренно изменённые расследования",
            "",
            "В них известна внесённая ошибка, поэтому их можно сверить и без ручной оценки.",
            "",
            f"- Судья отклонил {caught['predicted']} из {len(changed)}",
            f"- Человек отклонил {caught['human']} из {len(changed)}",
            "",
            "Эта сверка не заменяет ручную оценку и на решение выше не влияет: "
            "ошибки придуманы заранее и заметнее настоящих.",
            "",
            "## Оценки",
            "",
            *table,
            *(["", "## Комментарии человека", "", *notes] if notes else []),
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="запросить недостающие оценки судьи")
    if parser.parse_args().run:
        predict()
    else:
        report()


if __name__ == "__main__":
    main()
