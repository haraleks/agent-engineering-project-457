"""Живые расследования для калибровки судьи. Модель платная, записи в GitHub нет."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from incident_agent.workflow import run

from .app import ROOT, repository
from .cases import cases, run_input

RUNS = ROOT / "judge" / "runs"
# Только dev: ответы holdout до итоговой проверки не смотрим.
PLAN = {
    "search-query-1": "search-query",
    "cart-saved-1": "cart-saved",
    "cart-saved-2": "cart-saved",
    "orders-returned-1": "orders-returned",
    "database-lost-1": "database-lost",
    "database-lost-2": "database-lost",
}
KEPT = ("runId", "mode", "model", "incidentKey", "baseSha", "configHash", "toolsHash", "stop")


def _investigate(name: str) -> str:
    case = next(case for case in cases("dev") if case["id"] == PLAN[name])
    result: dict[str, Any] = run({**run_input(case), "phase": "investigate"})
    stage = result.get("investigation") or {}
    kept = {key: result[key] for key in KEPT}
    kept["investigation"] = {key: value for key, value in stage.items() if key != "trace"}
    text = json.dumps(kept, ensure_ascii=False, indent=2) + "\n"
    (RUNS / f"{name}.json").write_text(text, encoding="utf-8")
    tokens = f"{stage.get('inputTokens')}/{stage.get('outputTokens')}"
    decision = (stage.get("report") or {}).get("decision")
    return f"{name}: {result['stop']} {decision} {tokens}"


def main() -> None:
    names = sys.argv[1:] or [name for name in PLAN if not (RUNS / f"{name}.json").is_file()]
    for case in {PLAN[name] for name in names}:
        repository(next(item["repository"] for item in cases() if item["id"] == case))
    RUNS.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        for line in pool.map(_investigate, names):
            print(line, flush=True)


if __name__ == "__main__":
    main()
