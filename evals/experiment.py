"""Сохраняет прогоны экспериментов и строит по ним сравнение и решение."""

import argparse
import json
import sys
from pathlib import Path
from statistics import mean
from typing import Any

from incident_agent.contracts import Refusal

from .candidate import BASE, manifest, names
from .cases import suite_case
from .compare import SAME, compare, interval
from .provenance import PROJECT
from .run_suite import choose
from .signals import SIGNALS
from .suite import load, measure
from .suite_report import report, summary

REPORTS = PROJECT / "reports/experiments"
REPEATS = 3
MAX_TOKEN_GROWTH = 0.05
SPENT = ("modelCalls", "inputTokens", "outputTokens")


def current(split: str) -> dict[str, str]:
    return measure([suite_case(case) for case in choose(split, [])])


def checked(state: dict[str, Any], name: str, split: str) -> dict[str, Any]:
    """Сохранённый прогон годится, только пока корпус, метки и грейдер не изменились."""
    for field, value in current(split).items():
        if state[field] != value:
            raise Refusal("VERSION_MISMATCH", f"{name}: {field} изменился, сравнение недопустимо")
    expected = manifest(name)
    for field, value in (
        ("version", expected["agentHash"]),
        ("model", expected["model"]),
        ("configHash", expected["configHash"]),
    ):
        if state[field] != value:
            raise Refusal("VERSION_MISMATCH", f"{name}: {field} не из candidate.json")
    return state


def saved(name: str) -> dict[str, Any]:
    return checked(load(REPORTS / name), name, "dev")


def save(source: Path, name: str, split: str) -> Path:
    """Копирует законченный прогон в reports. Локальные пути машины туда не попадают."""
    state = checked(load(source), name, split)
    if state["stop"] != "COMPLETE":
        raise Refusal("UNFINISHED_SUITE", f"{name}: {state['stop']}")
    target = REPORTS / (name if split == "dev" else f"{split}-{name}")
    target.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    text = text.replace(str(PROJECT), "/repo").replace(str(Path.home()), "/home")
    (target / "suite.json").write_text(text + "\n", encoding="utf-8")
    (target / "report.md").write_text(report(json.loads(text)), encoding="utf-8")
    return target


def difference(left: list[dict[str, Any]], right: list[dict[str, Any]], value: Any) -> Any:
    """Средняя парная разница и её интервал по случаям. Пары без значения не считаются."""
    other = {(row["caseId"], row["repeat"]): row for row in right}
    groups: dict[str, list[float]] = {}
    sides: list[tuple[float, float]] = []
    for row in left:
        pair = value(row), value(other[row["caseId"], row["repeat"]])
        if None in pair:
            continue
        sides.append(pair)
        groups.setdefault(row["caseId"], []).append(float(pair[1]) - float(pair[0]))
    if not sides:
        return None
    return {
        "pairs": len(sides),
        "unknown": len(left) - len(sides),
        "left": mean(pair[0] for pair in sides),
        "right": mean(pair[1] for pair in sides),
        "delta": mean(pair[1] - pair[0] for pair in sides),
        "interval95": interval(list(groups.values())),
    }


def decide(compared: dict[str, Any], signal: dict[str, Any], tokens: dict[str, Any]) -> list[str]:
    """Причины оставить исходную версию. Пустой список: кандидат принят.

    Правило записано в evals/experiments/README.md до прогонов.
    """
    reasons = []
    if compared["regressions"] > compared["wins"]:
        reasons.append("регрессий больше, чем побед")
    if compared["interval95"][0] > 0:
        return reasons
    if compared["regressions"]:
        reasons.append("есть регрессии, а прирост успеха не подтверждён")
    if signal is None or signal["interval95"][1] >= 0:
        reasons.append("уменьшение целевой ошибки не подтверждено")
    if tokens is None or tokens["delta"] > MAX_TOKEN_GROWTH * tokens["left"]:
        reasons.append("входных токенов стало больше чем на 5 % или их расход неизвестен")
    return reasons


def evaluate(base: dict[str, Any], candidate: dict[str, Any], signal: str) -> dict[str, Any]:
    compared = compare(base, candidate)
    rows = base["rows"], candidate["rows"]
    signals = {
        name: difference(*rows, lambda row, found=found: found(row["run"]))
        for name, found in SIGNALS.items()
    }
    spent = {
        name: difference(*rows, lambda row, name=name: row["usage"][name]) for name in SPENT
    } | {"durationMs": difference(*rows, lambda row: row["durationMs"])}
    reasons = decide(compared, signals[signal], spent["inputTokens"])
    return {
        "compare": compared,
        "signal": signal,
        "signals": signals,
        "spent": spent,
        "accepted": not reasons,
        "reasons": reasons,
    }


def choice(results: dict[str, dict[str, Any]]) -> str:
    """Одна итоговая версия. Сочетание кандидатов не измерялось, поэтому не выбирается."""
    accepted = [name for name, result in results.items() if result["accepted"]]
    return min(
        accepted,
        key=lambda name: (
            -results[name]["compare"]["delta"],
            results[name]["spent"]["inputTokens"]["delta"],
        ),
        default=BASE,
    )


def _span(value: dict[str, Any] | None, form: str = "{:+.2f}") -> str:
    if value is None:
        return "неизвестно"
    low, high = (form.format(edge) for edge in value["interval95"])
    return f"{form.format(value['delta'])} [{low}; {high}]"


def tables(states: dict[str, dict[str, Any]], results: dict[str, dict[str, Any]]) -> str:
    cases = sorted({row["caseId"] for row in states[BASE]["rows"]})
    lines = ["# Сравнение версий агента", "", "Файл строит `make experiment-report`.", ""]
    lines += ["## Успехи по случаям", "", f"| Случай | {' | '.join(states)} |"]
    lines += ["| --- |" + " --- |" * len(states)]
    for case in cases:
        cells = []
        for state in states.values():
            wins = [row["grade"]["success"] for row in state["rows"] if row["caseId"] == case]
            cells.append(f"{sum(wins)} из {len(wins)}")
        lines.append(f"| `{case}` | {' | '.join(cells)} |")
    totals = [summary(state)["quality"] for state in states.values()]
    lines.append(f"| Всего | {' | '.join(f'{t["successes"]} из {t["started"]}' for t in totals)} |")
    lines.append(f"| Не завершены | {' | '.join(str(t['unfinished']) for t in totals)} |")
    for name, result in results.items():
        compared, signals, spent = result["compare"], result["signals"], result["spent"]
        low, high = compared["interval95"]
        lines += [
            "",
            f"## {BASE} и {name}",
            "",
            manifest(name)["factor"] + ".",
            "",
            "| Показатель | Значение |",
            "| --- | --- |",
            f"| Пары, случаи | {compared['count']}, {compared['cases']} |",
            f"| Победы, регрессии | {compared['wins']}, {compared['regressions']} |",
            f"| Разница доли успехов | {compared['delta']:+.2f} [{low:+.2f}; {high:+.2f}] |",
            "",
            "Разница это кандидат минус база, в скобках 95-процентный интервал по случаям.",
            "",
            "| Среднее на попытку | Пар | База | Кандидат | Разница |",
            "| --- | --- | --- | --- | --- |",
        ]
        for key, item in signals.items():
            mark = " (цель)" if key == result["signal"] else ""
            if item is None:
                lines.append(f"| `{key}`{mark} | 0 | | | неизвестно |")
                continue
            lines.append(
                f"| `{key}`{mark} | {item['pairs']} | {item['left']:.0%} | {item['right']:.0%} "
                f"| {_span(item)} |"
            )
        for key, item in spent.items():
            if item is None:
                lines.append(f"| `{key}` | 0 | | | неизвестно |")
                continue
            lines.append(
                f"| `{key}` | {item['pairs']} | {item['left']:,.0f} | {item['right']:,.0f} "
                f"| {_span(item, '{:+,.0f}')} |"
            )
        verdict = "принят" if result["accepted"] else "не принят: " + "; ".join(result["reasons"])
        lines += ["", f"Кандидат {verdict}."]
    lines += ["", f"Итоговая версия: `{choice(results)}`.", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, help="каталог законченного прогона в var/evals/suites")
    options = parser.parse_args()
    if options.save:
        state = load(options.save)
        name = state.get("candidate")
        if not name:
            parser.error("это прогон без CANDIDATE")
        found = [split for split in ("dev", "holdout") if _same(state, split)]
        if not found:
            parser.error("корпус, разметка или грейдер изменились после прогона")
        print(save(options.save, name, found[0]))
        return
    states = {name: saved(name) for name in names()}
    if any(len(state["rows"]) != REPEATS * state_cases(state) for state in states.values()):
        parser.error(f"нужно {REPEATS} повтора на каждый случай")
    results = {
        name: evaluate(states[BASE], states[name], manifest(name)["signal"])
        for name in states
        if name != BASE
    }
    kept = {"chosen": choice(results), "experiments": results}
    text = json.dumps(kept, ensure_ascii=False, indent=2) + "\n"
    (REPORTS / "comparison.json").write_text(text, encoding="utf-8")
    (REPORTS / "comparison.md").write_text(tables(states, results), encoding="utf-8")
    print(tables(states, results))


def state_cases(state: dict[str, Any]) -> int:
    return len({row["caseId"] for row in state["rows"]})


def _same(state: dict[str, Any], split: str) -> bool:
    now = current(split)
    return all(state[name] == now[name] for name in SAME)


if __name__ == "__main__":
    try:
        main()
    except Refusal as refusal:
        sys.exit(str(refusal))
