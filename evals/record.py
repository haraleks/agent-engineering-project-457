"""Запись событий на стенде: настоящее приложение в Docker, настоящий Sentry SDK.

События уже записаны и лежат в корпусе. Повторная запись даёт новые event_id, поэтому после
неё нужно обновить случаи и разметку.
"""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .app import CORPUS, export, var_dir, versions

# Нагрузчик исполняется в контейнере, как и scripts/traffic.ts приложения. Поисковый адрес
# строит код самой версии, готовой строкой он задаётся только для стороннего клиента.
LOADER = """
const [load, runId, rounds] = JSON.parse(process.argv[1]);
const { searchUrl } = await import("/app/public/api.js");
for (let round = 0; round < rounds; round++) {
  for (const { method = "GET", path, term, body } of load) {
    await fetch(new URL(term === undefined ? path : searchUrl(term), "http://127.0.0.1:8080"), {
      method,
      headers: { "content-type": "application/json", "x-run-id": runId },
      ...(body ? { body: JSON.stringify(body) } : {}),
    }).then((response) => response.text());
  }
}
"""
DROP = (
    'const { DatabaseSync } = await import("node:sqlite");'
    'new DatabaseSync("/app/var/shop.sqlite").exec("DROP TABLE products");'
)
# Сбои среды, которых в коде приложения нет.
FAULTS = {
    "database-file-removed": ["rm", "/app/var/shop.sqlite"],
    "products-table-dropped": ["node", "--input-type=module", "-e", DROP],
}


def recordings() -> dict[str, dict[str, Any]]:
    return json.loads((CORPUS / "recordings.json").read_text(encoding="utf-8"))


def _docker(*arguments: str) -> str:
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True, check=False)
    if done.returncode:
        raise RuntimeError(f"docker {arguments[0]}: {done.stderr.strip()[-600:]}")
    return done.stdout.strip()


def _wait(container: str) -> None:
    for _ in range(60):
        state = _docker("inspect", "--format", "{{.State.Health.Status}}", container)
        if state == "healthy":
            return
        time.sleep(0.5)
    raise RuntimeError(f"стенд не запустился: {_docker('logs', container)[-600:]}")


def record(name: str) -> dict[str, int]:
    """Запускает версию с чистой базой, вносит сбой, даёт нагрузку и сохраняет журналы."""
    item = recordings()[name]
    sha = versions()[item["version"]]["sha"]
    image = f"incident-corpus:{sha[:12]}"
    work = var_dir() / "record"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        directory = Path(temporary)
        export(item["version"], directory)
        _docker("build", "--quiet", "--tag", image, str(directory / "app"))
        data = directory / "data"
        data.mkdir()
        user = f"{os.getuid()}:{os.getgid()}"
        settings = ("--env", f"RELEASE={sha}", "--env", "RUN_ID=manual", "--user", user)
        mount = f"{data}:/app/var"
        container = _docker("run", "--detach", *settings, "--volume", mount, image)
        try:
            _wait(container)
            if item["fault"]:
                _docker("exec", container, *FAULTS[item["fault"]])
            run_id, rounds = item["runId"], item["rounds"]
            if item["load"] == "scripts/traffic.ts":
                options = ("--env", f"TRAFFIC_RUN_ID={run_id}", "--env", f"ROUNDS={rounds}")
                _docker("exec", *options, container, "node", item["load"])
            else:
                load = json.dumps([item["load"], run_id, rounds])
                command = ("node", "--input-type=module", "-e", LOADER, load)
                _docker("exec", container, *command)
        finally:
            _docker("stop", "--time", "5", container)
            _docker("rm", container)
        target = CORPUS / "recordings" / name
        target.mkdir(parents=True, exist_ok=True)
        counts = {}
        for file in ("events.jsonl", "requests.jsonl"):
            found = data / file
            found.touch()
            shutil.copyfile(found, target / file)
            counts[file] = len(found.read_text(encoding="utf-8").splitlines())
        return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=sorted(recordings()), help="имя записи")
    print(json.dumps(record(parser.parse_args().name)))


if __name__ == "__main__":
    main()
