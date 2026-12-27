"""Модельный судья: следуют ли выводы расследования из свидетельств.

Роль вспомогательная (role=advisory). Вердикт не меняет признаков грейдера и не заменяет
проверку поведения.
"""

import hashlib
import json
from typing import Any

import anthropic

from incident_agent.contracts import ModelConfig, Refusal, parse, to_json
from incident_agent.models import check_model

from .app import ROOT

RUBRIC = ROOT / "judge" / "rubric-v1.md"
VERDICTS = ("supported", "unsupported", "uncertain")
# Не та модель, что у агента: свои ошибки модель замечает хуже.
MODEL = {"provider": "anthropic", "id": "claude-opus-5-6"}
EFFORT = "high"
MAX_TOKENS = 16_000
SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "verdict": {"type": "string", "enum": list(VERDICTS)},
    },
    "required": ["reason", "verdict"],
    "additionalProperties": False,
}


def rubric_hash() -> str:
    return hashlib.sha256(RUBRIC.read_bytes()).hexdigest()


def material(run: Any) -> dict[str, Any]:
    """Только отчёт и свидетельства. Исход запуска подсказал бы судье ответ."""
    stage = run.get("investigation") if isinstance(run, dict) else None
    if not isinstance(stage, dict) or not isinstance(stage.get("report"), dict):
        raise Refusal("INVESTIGATION_REQUIRED", "run.investigation.report")
    return {"report": stage["report"], "evidence": stage.get("evidence") or []}


def judge(run: Any, model: Any) -> dict[str, Any]:
    config = parse(ModelConfig, model)
    if config.provider == "scripted":
        raise Refusal("MOCK_IS_NOT_JUDGE")
    if config.provider != "anthropic":
        raise Refusal("JUDGE_PROVIDER_UNSUPPORTED", config.provider)
    task = to_json(material(run))
    check_model(config)
    try:
        # Запасная модель при отказе не включена: калибровка относится к одной модели.
        with anthropic.Anthropic() as client:
            answer = client.messages.create(
                model=config.id,
                max_tokens=MAX_TOKENS,
                system=RUBRIC.read_text(encoding="utf-8"),
                messages=[{"role": "user", "content": task}],
                output_config={
                    "effort": EFFORT,
                    "format": {"type": "json_schema", "schema": SCHEMA},
                },
            )
    except anthropic.APIError as error:
        raise Refusal("JUDGE_ERROR", type(error).__name__) from None
    # Отказ и обрезанный ответ это сбой судьи, а не вердикт uncertain.
    if answer.stop_reason != "end_turn":
        raise Refusal("JUDGE_ERROR", f"stop_reason={answer.stop_reason}")
    text = "".join(block.text for block in answer.content if block.type == "text")
    try:
        value = json.loads(text)
        verdict, reason = value["verdict"], value["reason"]
    except ValueError, KeyError, TypeError:
        raise Refusal("JUDGE_ERROR", "invalid reply") from None
    if verdict not in VERDICTS or not isinstance(reason, str) or not reason.strip():
        raise Refusal("JUDGE_ERROR", "invalid verdict")
    return {
        "verdict": verdict,
        "reason": reason,
        "model": answer.model,
        "rubricHash": rubric_hash(),
        "role": "advisory",
        "effort": EFFORT,
        "inputTokens": answer.usage.input_tokens,
        "outputTokens": answer.usage.output_tokens,
    }
