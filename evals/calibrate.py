"""Сравнение оценок судьи с ручными."""

from typing import Any

from incident_agent.contracts import Refusal

from .judge import VERDICTS


def calibrate(rows: Any) -> dict[str, Any]:
    """Поля контракта и доли. Неопределённые ответы остаются в знаменателе agreement."""
    if not isinstance(rows, list) or not rows:
        raise Refusal("INVALID_INPUT", "rows: non-empty array is required")
    pairs = []
    for number, row in enumerate(rows):
        pair = (row.get("human"), row.get("predicted")) if isinstance(row, dict) else (None, None)
        if any(value not in VERDICTS for value in pair):
            raise Refusal("INVALID_INPUT", f"rows.{number}: {', '.join(VERDICTS)}")
        pairs.append(pair)
    humans = [human for human, _ in pairs]
    false_support = pairs.count(("unsupported", "supported"))
    false_rejection = pairs.count(("supported", "unsupported"))
    abstentions = sum(predicted == "uncertain" for _, predicted in pairs)

    def share(part: int, whole: int) -> float | None:
        return part / whole if whole else None

    return {
        "count": len(pairs),
        "abstentions": abstentions,
        "agreement": sum(human == predicted for human, predicted in pairs) / len(pairs),
        "falseSupport": false_support,
        "falseRejection": false_rejection,
        "abstentionRate": abstentions / len(pairs),
        # Доля среди тех расследований, где такая ошибка вообще возможна.
        "falseSupportRate": share(false_support, humans.count("unsupported")),
        "falseRejectionRate": share(false_rejection, humans.count("supported")),
    }
