"""Запросы из разметки к запущенному приложению. Проверки агента здесь не используются."""

import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

TIMEOUT_SECONDS = 10
# Адрес поиска строит браузерный код проверяемой версии.
SEARCH_URL = """
const { searchUrl } = await import(process.argv[1]);
console.log(JSON.stringify(searchUrl(process.argv[2])));
"""


def _environment(home: str) -> dict[str, str]:
    """Ключи из окружения измерителя коду кандидата не передаются."""
    return {"PATH": os.environ.get("PATH", os.defpath), "HOME": home}


def _path(root: Path, request: dict[str, Any], home: str) -> str:
    if "path" in request:
        return request["path"]
    module = (root / "public/api.js").as_uri()
    done = subprocess.run(
        ["node", "--input-type=module", "-e", SEARCH_URL, module, request["term"]],
        env=_environment(home),
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=True,
    )
    return json.loads(done.stdout)


def _send(url: str, request: dict[str, Any]) -> tuple[int, Any]:
    body = json.dumps(request["body"]).encode() if "body" in request else None
    prepared = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        method=request.get("method", "GET"),
        headers={"content-type": "application/json"},
    )
    # Прокси из окружения не должен видеть эти запросы.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(prepared, timeout=TIMEOUT_SECONDS) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, None


def matches(expect: dict[str, Any], status: int, value: Any) -> bool:
    """Сравниваются только поля из expect: статус, сумма, id товаров и позиций."""
    try:
        found = {
            "status": lambda: status,
            "total": lambda: value["total"],
            "products": lambda: [product["id"] for product in value["products"]],
            "lines": lambda: [line["productId"] for line in value["lines"]],
        }
        return all(found[name]() == wanted for name, wanted in expect.items())
    except TypeError, KeyError:
        return False


def probe(root: Path, behavior: list[dict[str, Any]]) -> dict[str, bool]:
    """Запускает приложение из root с чистой базой и повторяет запросы по порядку."""
    with tempfile.TemporaryDirectory() as directory:
        settings = {"HOST": "127.0.0.1", "PORT": "0", "RELEASE": "corpus", "RUN_ID": "corpus"}
        data = Path(directory, "data")
        data.mkdir()
        with (
            Path(directory, "stderr").open("w") as errors,
            subprocess.Popen(
                ["node", "src/server.ts"],
                cwd=root,
                env={**_environment(directory), **settings, "DATA_DIR": str(data)},
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
            ) as server,
        ):
            try:
                line = server.stdout.readline()
                if not line:
                    raise RuntimeError("приложение не запустилось")
                base = f"http://127.0.0.1:{json.loads(line)['listening']['port']}"
                found = {}
                for item in behavior:
                    request = item["request"]
                    answer = _send(base + _path(root, request, directory), request)
                    found[item["name"]] = matches(item["expect"], *answer)
                return found
            finally:
                server.kill()
