"""Наблюдаемые ошибки агента, которые должны уменьшить эксперименты.

Признаки считаются обычным кодом по записям запуска. На `grade.success` они не влияют.
"""

from typing import Any

UNCONFIRMED = "ДЕФЕКТ НЕ ПОДТВЕРЖДЁН"
MIN_CHECK_WORDS = 3


def _trace(run: dict[str, Any], stage: str) -> list[dict[str, Any]]:
    return (run.get(stage) or {}).get("trace") or []


def weak_check(run: dict[str, Any]) -> bool | None:
    """Отчёт расследования отклонён как INVALID_REPORT или проверка гипотезы это заглушка."""
    stage = run.get("investigation")
    if not stage:
        return None
    hypotheses = (stage.get("report") or {}).get("hypotheses") or []
    stub = any(len(str(item.get("check")).split()) < MIN_CHECK_WORDS for item in hypotheses)
    return stub or "INVALID_REPORT" in (stage.get("validationErrors") or [])


def unconfirmed_test(run: dict[str, Any]) -> bool | None:
    """Хотя бы одна проверка показала, что новый тест не ловит дефект на исходном коде."""
    if not run.get("repair"):
        return None
    outputs = [
        str((item["result"].get("data") or {}).get("output"))
        for item in _trace(run, "repair")
        if item["name"] == "run_checks"
    ]
    return any(output.startswith(UNCONFIRMED) for output in outputs)


def line_limit(run: dict[str, Any]) -> bool | None:
    """Хотя бы один запрос read_file больше 80 строк. Только наблюдение, без эксперимента."""
    if not run.get("investigation"):
        return None
    items = [*_trace(run, "investigation"), *_trace(run, "repair")]
    return any(item["result"].get("error") == "LINE_LIMIT" for item in items)


SIGNALS = {"weakCheck": weak_check, "unconfirmedTest": unconfirmed_test, "lineLimit": line_limit}
