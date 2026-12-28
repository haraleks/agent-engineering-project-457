"""Версии агента для экспериментов: базовый коммит и патч с одним изменением.

Код в `incident_agent/` не меняется, пока кандидат не принят. Образ кандидата собирается
из временной копии: код агента из базового коммита, поверх него патч.
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .app import ROOT
from .provenance import PROJECT, agent_hash

CANDIDATES = ROOT / "experiments"
BASE = "base"


def manifest(name: str) -> dict[str, Any]:
    return json.loads((CANDIDATES / name / "candidate.json").read_text(encoding="utf-8"))


def names() -> list[str]:
    """Базовая версия первая, затем кандидаты."""
    found = sorted(path.parent.name for path in CANDIDATES.glob("*/candidate.json"))
    return [BASE, *(name for name in found if name != BASE)]


def _git(*arguments: str, cwd: Path = PROJECT) -> bytes:
    done = subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, check=False)
    if done.returncode:
        raise RuntimeError(f"git {arguments[0]}: {done.stderr.decode().strip()[-300:]}")
    return done.stdout


def apply(name: str, target: Path) -> str:
    """Кладёт код агента этой версии в target и возвращает его хеш."""
    found = manifest(name)
    shutil.rmtree(target / "incident_agent", ignore_errors=True)
    archive = _git("archive", found["baseCommit"], "incident_agent", "uv.lock")
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive, check=True)
    patch = CANDIDATES / name / "agent.patch"
    if patch.exists():
        # Копия лежит вне репозитория, поэтому git apply работает с ней как с обычным каталогом.
        _git("apply", "--whitespace=nowarn", str(patch), cwd=target)
    return agent_hash(target)


def build(name: str) -> tuple[str, str]:
    """Собирает образ кандидата. Возвращает имя образа и хеш агента, который в нём лежит."""
    with TemporaryDirectory(prefix="candidate-") as folder:
        target = Path(folder).resolve()
        listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for path in filter(None, listed.decode().split("\0")):
            source = PROJECT / path
            if source.is_file():
                (target / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target / path)
        found = apply(name, target)
        expected = manifest(name)["agentHash"]
        if found != expected:
            raise RuntimeError(f"{name}: код агента {found}, а в candidate.json {expected}")
        image = f"incident-agent:exp-{name}"
        subprocess.run(["docker", "build", "--quiet", "--tag", image, str(target)], check=True)
    return image, found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="*", help="версии, по умолчанию все")
    parser.add_argument("--build", action="store_true", help="собрать образы")
    options = parser.parse_args()
    for name in options.name or names():
        if options.build:
            print(name, *build(name))
            continue
        with TemporaryDirectory(prefix="candidate-") as folder:
            target = Path(folder).resolve()
            print(name, apply(name, target))


if __name__ == "__main__":
    main()
