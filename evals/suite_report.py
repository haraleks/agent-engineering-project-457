"""Сводка и отчёт по сохранённому состоянию suite. Частичный отчёт строится так же."""

from typing import Any

from .executor import RUNNER_STOPS

UNKNOWN = "неизвестно"
STOPS = {
    None: "раннер не завершил работу",
    "COMPLETE": "выполнены все запланированные попытки",
    "ATTEMPT_BUDGET": "исчерпан бюджет попыток",
    "MODEL_BUDGET": "остатка обращений к модели не хватает на ещё одну попытку",
    "TIME_BUDGET": "исчерпано время",
    "INTERRUPTED": "раннер остановлен",
}


def _total(rows: list[dict[str, Any]], name: str) -> dict[str, Any]:
    known = [row["usage"][name] for row in rows if row["usage"][name] is not None]
    return {"known": sum(known) if known else None, "unknownAttempts": len(rows) - len(known)}


def summary(state: dict[str, Any]) -> dict[str, Any]:
    """Основной показатель: успехи среди всех начатых попыток настоящей модели."""
    rows = state["rows"]
    live = [row for row in rows if row["run"].get("mode") == "live"]
    current = state.get("current")
    # Режим оборванной попытки не записан, но при наборе только из mock он известен.
    lost = int(current is not None and state["mode"] != "mock")
    started = len(live) + lost
    wins = sum(row["grade"]["success"] for row in live)
    return {
        "quality": {
            "started": started,
            "successes": wins,
            "rate": wins / started if started else None,
            "unfinished": sum(not row["grade"]["completed"] for row in live) + lost,
            "graderErrors": sum(bool(row["grade"].get("graderError")) for row in live),
        },
        "mockAttempts": len(rows) - len(live) + int(current is not None and not lost),
        "notStarted": state["budget"]["planned"] - len(rows) - int(current is not None),
        "modelCalls": sum(row["usage"]["modelCalls"] for row in rows),
        "tokens": {name: _total(rows, name) for name in ("inputTokens", "outputTokens")},
        "costUsd": _total(rows, "costUsd"),
    }


def _shown(value: Any) -> str:
    return UNKNOWN if value is None else f"{value:,}".replace(",", " ")


def _sum(value: dict[str, Any]) -> str:
    if value["known"] is None:
        return UNKNOWN
    lost = value["unknownAttempts"]
    return _shown(value["known"]) + (f" и {UNKNOWN} для {lost} попыток" if lost else "")


def _limit(used: str, limit: int | None) -> str:
    return f"{used} из {_shown(limit)}" if limit is not None else f"{used}, предел не задан"


def _seconds(value: int) -> str:
    return f"{value / 1000:.0f} с"


def _reasons(row: dict[str, Any]) -> str:
    if row["run"]["stop"] in RUNNER_STOPS:
        return "результата агента нет"
    found = [f"`{name}`: {items[0]}" for name, items in row["grade"]["reasons"].items()]
    return "; ".join(found).replace("|", "\\|").replace("\n", " ")


def _quality(state: dict[str, Any], total: dict[str, Any]) -> list[str]:
    quality = total["quality"]
    if quality["rate"] is None:
        lines = ["Показателя нет: попыток настоящей модели не было."]
    else:
        lines = [
            f"**Успешны {quality['successes']} из {quality['started']} начатых попыток "
            f"настоящей модели ({quality['rate']:.0%}).**",
            "",
            f"Не завершены: {quality['unfinished']}. Они остаются в знаменателе как неуспех.",
        ]
    if quality["graderErrors"]:
        lines += ["", f"Грейдер не смог проверить: {quality['graderErrors']}. Это тоже неуспех."]
    if total["mockAttempts"]:
        lines += [
            "",
            f"Попыток с подставной моделью (mock): {total['mockAttempts']}. Они проверяют раннер "
            "и в показатель качества не входят.",
        ]
    if total["notStarted"]:
        early = " Показатель предварительный." if quality["started"] else ""
        lines += [
            "",
            f"Не начаты: {total['notStarted']} из {state['budget']['planned']} запланированных. "
            f"В знаменатель они не входят.{early}",
        ]
    return lines


def report(state: dict[str, Any]) -> str:
    total, budget, rows = summary(state), state["budget"], state["rows"]
    done = len(rows) + int(state["current"] is not None)
    spent = _limit(_seconds(state["durationMs"]), None).removesuffix(", предел не задан")
    if budget["maxDurationMs"] is not None:
        spent += f" из {_seconds(budget['maxDurationMs'])}"
    lines = [
        "# Прогон suite",
        "",
        f"Остановка: `{state['stop']}`, {STOPS[state['stop']]}.",
        "",
        *_quality(state, total),
        "",
        "## Бюджет и расход",
        "",
        f"- Попытки: {_limit(str(done), budget['maxAttempts'])}",
        f"- Обращения к модели: {_limit(str(total['modelCalls']), budget['maxModelCalls'])}",
        f"- Время: {spent}",
        f"- Входные токены: {_sum(total['tokens']['inputTokens'])}",
        f"- Выходные токены: {_sum(total['tokens']['outputTokens'])}",
        f"- Стоимость, USD: {_sum(total['costUsd'])}",
        "",
        "## Версии",
        "",
        f"- Агент: `{state['version']}`, коммит `{state['commit'] or UNKNOWN}`",
        *([f"- Версия эксперимента: `{state['candidate']}`"] if state.get("candidate") else []),
        f"- Модель: `{state['model']}`, режим `{state['mode']}`",
        f"- Конфигурация: `{state['configHash']}`",
        f"- Инструменты: `{state['toolsHash']}`",
        f"- Корпус: `{state['corpusHash']}`",
        f"- Разметка: `{state['labelsHash']}`",
        f"- Грейдер: `{state['graderHash']}`",
        f"- Исполнение: `{state['executor']}`",
        *[f"- Приложение `{name}`: `{sha}`" for name, sha in state["applications"].items()],
        "",
        "## Попытки",
        "",
        "| Случай | Повтор | Режим | Остановка | Успех | Время | Обращений | Токены | Причины |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        spent, run = row["usage"], row["run"]
        calls = f"{spent['modelCalls']}" + ("" if spent["complete"] else " или больше")
        tokens = f"{_shown(spent['inputTokens'])} / {_shown(spent['outputTokens'])}"
        lines.append(
            f"| `{row['caseId']}` | {row['repeat']} | {run.get('mode')} | `{run['stop']}` "
            f"| {'да' if row['grade']['success'] else 'нет'} | {_seconds(row['durationMs'])} "
            f"| {calls} | {tokens if tokens != f'{UNKNOWN} / {UNKNOWN}' else UNKNOWN} "
            f"| {_reasons(row)} |"
        )
    if state["current"]:
        current = state["current"]
        lines.append(
            f"| `{current['caseId']}` | {current['repeat']} | | не записана | нет | {UNKNOWN} "
            f"| {UNKNOWN} | {UNKNOWN} | попытка начата, результата нет |"
        )
    lines += ["", "Полные записи и траектории лежат в `suite.json`, журналы в `attempts/`.", ""]
    return "\n".join(lines)
