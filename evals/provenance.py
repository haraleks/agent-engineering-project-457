"""Версии агента и грейдера. Результаты разных версий грейдера сравнивать нельзя."""

import hashlib
import json
import subprocess
from pathlib import Path

from incident_agent.tools import tools_hash

from .app import ROOT

PROJECT = ROOT.parent
GRADER = ("grade.py", "replay.py", "remote.py", "behavior.py")


def grader_hash() -> str:
    return hashlib.sha256(b"\0".join((ROOT / name).read_bytes() for name in GRADER)).hexdigest()


def agent_hash(project: Path = PROJECT) -> str:
    """Хеш кода агента и его зависимостей. Работает и в образе, где нет Git."""
    files = [*sorted((project / "incident_agent").rglob("*.py")), project / "uv.lock"]
    total = hashlib.sha256()
    for path in files:
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        total.update(f"{path.relative_to(project).as_posix()} {content}\n".encode())
    return total.hexdigest()


def versions() -> dict[str, str]:
    """Что записать в отчёт о самом агенте. В образе кандидата значения берутся из образа."""
    return {"version": agent_hash(), "toolsHash": tools_hash()}


def commit() -> str | None:
    """Коммит репозитория, если он известен. Точную версию кода задаёт agent_hash."""
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=Path(PROJECT),
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() or None if done.returncode == 0 else None


if __name__ == "__main__":
    print(json.dumps(versions()))
