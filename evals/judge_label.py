"""Страница ручной оценки. Не показывает ни источник расследования, ни ответы судьи."""

import json
import os
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from incident_agent.journal import write_atomically

from .app import ROOT
from .judge import RUBRIC, VERDICTS, rubric_hash
from .judge_set import items

HUMAN = ROOT / "judge" / "human.json"
PORT = int(os.environ.get("LABEL_PORT") or 8765)


def labels() -> dict[str, Any]:
    """Оценки по id. Относятся к одной версии рубрики."""
    if not HUMAN.is_file():
        return {}
    value = json.loads(HUMAN.read_text(encoding="utf-8"))
    if value["rubricHash"] != rubric_hash():
        raise RuntimeError("рубрика изменилась после ручной оценки, оцените заново")
    return value["labels"]


def _event(value: dict[str, Any]) -> str:
    """Существенные поля события. Судья получает событие целиком."""
    exception = value["exception"]["values"][-1]
    lines = [f"{exception['type']}: {exception['value']}", ""]
    request = value.get("request") or {}
    lines += [f"{request.get('method')} {request.get('url')}"]
    if request.get("query_string"):
        lines.append(f"query_string: {request['query_string']}")
    lines += [f"{name}: {text}" for name, text in (request.get("headers") or {}).items()]
    lines += ["", f"release: {value['release']}", f"tags: {json.dumps(value['tags'])}", ""]
    for frame in reversed(exception["stacktrace"]["frames"]):
        if frame.get("in_app"):
            place = f"{frame['filename']}:{frame['lineno']}:{frame['colno']}"
            lines += [f"{frame['function']} ({place})", f"    {frame.get('context_line', '')}"]
    lines += ["", "breadcrumbs:"]
    lines += [f"{item['timestamp']} {item.get('message')}" for item in value["breadcrumbs"]]
    lines += [f"{value['timestamp']} ошибка"]
    contexts = value.get("contexts") or {}
    lines += ["", f"os: {json.dumps(contexts.get('os'), ensure_ascii=False)}"]
    lines += [f"app: {json.dumps(contexts.get('app'), ensure_ascii=False)}"]
    return "\n".join(lines)


def _source(value: dict[str, Any]) -> str:
    start = value["from"]
    return "\n".join(f"{start + index:4} {line}" for index, line in enumerate(value["lines"]))


def _data() -> dict[str, Any]:
    shown = []
    for item in items():
        stage = item["run"]["investigation"]
        evidence = [
            {
                "id": one["id"],
                "text": (_event if one["kind"] == "event" else _source)(one["value"]),
            }
            for one in stage["evidence"]
        ]
        shown.append({"id": item["id"], "report": stage["report"], "evidence": evidence})
    return {"items": shown, "labels": labels(), "rubric": RUBRIC.read_text(encoding="utf-8")}


def _save(body: Any) -> dict[str, Any]:
    known = {item["id"] for item in items()}
    if body["id"] not in known or body["verdict"] not in VERDICTS:
        raise ValueError("unknown id or verdict")
    found = labels() | {
        body["id"]: {
            "verdict": body["verdict"],
            "note": str(body.get("note") or "").strip()[:2000],
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    }
    write_atomically(HUMAN, {"rubricHash": rubric_hash(), "labels": found})
    return found


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, kind: str, content: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status: int, value: Any) -> None:
        self._reply(status, "application/json", json.dumps(value, ensure_ascii=False).encode())

    def do_GET(self) -> None:
        if self.path == "/":
            self._reply(200, "text/html", (ROOT / "judge" / "label.html").read_bytes())
        elif self.path == "/data":
            self._json(200, _data())
        else:
            self._json(404, {"error": "NOT_FOUND"})

    def do_POST(self) -> None:
        # Чужая страница в браузере не может отправить JSON без разрешения сервера.
        if self.path != "/label" or self.headers.get("Content-Type") != "application/json":
            self._json(404, {"error": "NOT_FOUND"})
            return
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 100_000)
            self._json(200, _save(json.loads(self.rfile.read(length))))
        except ValueError, KeyError, TypeError:
            self._json(400, {"error": "INVALID_INPUT"})

    def log_message(self, *_: Any) -> None:
        return


def main() -> None:
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"Оценка расследований: http://127.0.0.1:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
