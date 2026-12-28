"""Операция compare: парное сравнение двух результатов suite на одних случаях и повторах."""

import random
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from incident_agent.contracts import Refusal

SEED = 457
SAMPLES = 10_000
# Разные корпуса, метки или правила оценки делают разницу версий агента неизмеримой.
SAME = ("corpusHash", "labelsHash", "graderHash")
STAGES = ("investigation", "repair")


def interval(groups: Sequence[Sequence[float]], seed: int = SEED) -> list[float]:
    """95-процентный интервал среднего. Выбираются случаи целиком: их повторы зависимы."""
    source = random.Random(seed)  # noqa: S311
    totals = [(sum(group), len(group)) for group in groups]
    means = []
    for _ in range(SAMPLES):
        chosen = source.choices(totals, k=len(totals))
        means.append(sum(total for total, _ in chosen) / sum(size for _, size in chosen))
    means.sort()
    return [means[round(0.025 * (SAMPLES - 1))], means[round(0.975 * (SAMPLES - 1))]]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _stages(run: dict[str, Any], name: str) -> Any:
    """Сумма по этапам. Одно неизвестное значение делает неизвестной всю сумму."""
    values = [_dict(run[stage]).get(name) for stage in STAGES if stage in run]
    return sum(values) if values and None not in values else None


def _side(row: dict[str, Any]) -> dict[str, Any]:
    run, grade = _dict(row.get("run")), _dict(row.get("grade"))
    usage = row.get("usage")
    names = ("inputTokens", "outputTokens", "costUsd")
    spent = usage if isinstance(usage, dict) else {name: _stages(run, name) for name in names}
    return {
        "success": grade["success"],
        "completed": grade.get("completed"),
        "stop": run.get("stop"),
        "durationMs": row.get("durationMs", run.get("durationMs")),
        **{name: spent.get(name) for name in names},
    }


def _rows(side: str, state: Any) -> dict[tuple[str, int], dict[str, Any]]:
    if not isinstance(state, dict) or not isinstance(state.get("rows"), list):
        raise Refusal("INVALID_INPUT", f"{side}: suite result is required")
    if state.get("current") is not None:
        raise Refusal("UNFINISHED_SUITE", f"{side}: последняя попытка не записана")
    found = {}
    for number, row in enumerate(state["rows"]):
        place = f"{side}.rows.{number}"
        row = _dict(row)
        name, repeat = row.get("caseId"), row.get("repeat")
        if not isinstance(name, str) or type(repeat) is not int or repeat < 0:
            raise Refusal("INVALID_INPUT", f"{place}: caseId and repeat are required")
        if type(_dict(row.get("grade")).get("success")) is not bool:
            raise Refusal("INVALID_INPUT", f"{place}: grade.success is required")
        if "mock" in {state.get("mode"), _dict(row.get("run")).get("mode")}:
            raise Refusal("MOCK_IS_NOT_QUALITY", f"{place}: подставная модель")
        if (name, repeat) in found:
            raise Refusal("DUPLICATE_PAIR", f"{side}: {name} #{repeat}")
        found[name, repeat] = row
    if not found:
        raise Refusal("INVALID_INPUT", f"{side}: нет попыток")
    return found


def compare(left: Any, right: Any) -> dict[str, Any]:
    """Слева исходная версия, справа кандидат. Незавершённая попытка это неуспех своей стороны."""
    rows = _rows("left", left), _rows("right", right)
    for name in SAME:
        values = left.get(name), right.get(name)
        if not all(isinstance(value, str) and value for value in values):
            raise Refusal("INVALID_INPUT", f"{name} is required")
        if values[0] != values[1]:
            raise Refusal("VERSION_MISMATCH", f"{name}: результаты сравнивать нельзя")
    lost = rows[0].keys() ^ rows[1].keys()
    if lost:
        name, repeat = min(lost)
        raise Refusal("MISSING_PAIR", f"{name} #{repeat} есть только в одном результате")

    pairs, scores = [], defaultdict(list)
    for name, repeat in sorted(rows[0]):
        sides = [_side(side[name, repeat]) for side in rows]
        score = int(sides[1]["success"]) - int(sides[0]["success"])
        scores[name].append(score)
        outcome = {1: "win", 0: "same", -1: "regression"}[score]
        pairs.append(
            {
                "caseId": name,
                "repeat": repeat,
                "outcome": outcome,
                "left": sides[0],
                "right": sides[1],
            }
        )
    outcomes = [pair["outcome"] for pair in pairs]
    wins, regressions = outcomes.count("win"), outcomes.count("regression")
    return {
        "count": len(pairs),
        "cases": len(scores),
        "wins": wins,
        "regressions": regressions,
        "delta": (wins - regressions) / len(pairs),
        "interval95": interval(list(scores.values())),
        "seed": SEED,
        "samples": SAMPLES,
        **{name: left[name] for name in SAME},
        "sides": {
            side: {
                **{name: state.get(name) for name in ("version", "model", "configHash")},
                "successes": sum(pair[side]["success"] for pair in pairs),
                "unfinished": sum(pair[side]["completed"] is False for pair in pairs),
            }
            for side, state in (("left", left), ("right", right))
        },
        "pairs": pairs,
    }
