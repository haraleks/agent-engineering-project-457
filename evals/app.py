"""Версии магазина из корпуса: у каждой свой репозиторий с постоянным SHA.

Рабочая копия агента клонируется целиком, поэтому в репозитории версии лежат только исходный
коммит приложения и она сама. Исправления и другие версии туда не попадают.
"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
CORPUS = ROOT / "corpus"
SOURCE = os.environ.get("APP_REPOSITORY") or "https://github.com/haraleks/incident-lab"
# Одинаковые автор, дата и сообщение дают одинаковый SHA на любой машине. Сообщение
# нейтральное: по нему нельзя узнать, что это за версия.
IDENTITY = {
    "GIT_AUTHOR_NAME": "incident-lab",
    "GIT_AUTHOR_EMAIL": "incident-lab@localhost",
    "GIT_AUTHOR_DATE": "2026-12-20T12:00:00Z",
    "GIT_COMMITTER_NAME": "incident-lab",
    "GIT_COMMITTER_EMAIL": "incident-lab@localhost",
    "GIT_COMMITTER_DATE": "2026-12-20T12:00:00Z",
}
MESSAGE = "chore: update incident-lab\n"


def var_dir() -> Path:
    return Path(os.environ.get("EVALS_VAR_DIR") or "var/evals").resolve()


def versions() -> dict[str, dict[str, Any]]:
    return json.loads((CORPUS / "versions.json").read_text(encoding="utf-8"))


def git(directory: Path, *arguments: str, **environment: str) -> str:
    """Личные настройки Git (подпись, хуки, переводы строк) изменили бы SHA."""
    clean = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(directory),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        **IDENTITY,
        **environment,
    }
    done = subprocess.run(
        ["git", *arguments], cwd=directory, env=clean, capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RuntimeError(f"git {arguments[0]}: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


def source(base: str) -> Path:
    """Служебная копия приложения с веткой base на исходном SHA. Агент её не клонирует."""
    target = var_dir() / "source.git"
    if not target.is_dir():
        var_dir().mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=var_dir()) as temporary:
            clone = Path(temporary, "clone")
            origin = SOURCE if "://" in SOURCE else str(Path(SOURCE).expanduser().resolve())
            git(Path(temporary), "clone", "--quiet", "--bare", "--", origin, str(clone))
            git(clone, "update-ref", "refs/heads/base", base)
            clone.rename(target)
    return target


def commit(directory: Path, base: str, patch: Path) -> str:
    """Коммит с изменением из patch поверх base. Рабочие файлы не нужны."""
    with tempfile.TemporaryDirectory() as temporary:
        index = {"GIT_INDEX_FILE": str(Path(temporary, "index"))}
        git(directory, "read-tree", base, **index)
        git(directory, "apply", "--cached", str(patch.resolve()), **index)
        tree = git(directory, "write-tree", **index)
    return git(directory, "commit-tree", tree, "-p", base, "-m", MESSAGE.strip())


def repository(version: str) -> Path:
    """Репозиторий версии. Имя каталога это SHA, а не название из корпуса."""
    known = versions()
    base, item = known["base"]["sha"], known[version]
    target = var_dir() / "app" / item["sha"]
    if target.is_dir():
        return target
    original = source(base)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        clone = Path(temporary, "clone")
        # Без --no-local Git копирует все объекты, и чужие версии остались бы доступны по SHA.
        options = (
            "--quiet",
            "--bare",
            "--no-local",
            "--no-tags",
            "--single-branch",
            "--branch",
            "base",
        )
        git(Path(temporary), "clone", *options, "--", str(original), str(clone))
        sha = commit(clone, base, CORPUS / item["patch"]) if item["patch"] else base
        if sha != item["sha"]:
            raise RuntimeError(f"{version}: получен {sha}, в versions.json записан {item['sha']}")
        git(clone, "update-ref", "refs/heads/main", sha)
        git(clone, "symbolic-ref", "HEAD", "refs/heads/main")
        git(clone, "update-ref", "-d", "refs/heads/base")
        git(clone, "remote", "remove", "origin")
        clone.rename(target)
    return target


def foreign_objects(directory: Path) -> set[str]:
    """Объекты, которые не относятся к истории версии: по ним можно восстановить чужой код."""
    stored = git(
        directory, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"
    ).split()
    reachable = git(directory, "rev-list", "--objects", "--no-object-names", "--all").split()
    return set(stored) - set(reachable)


def export(version: str, directory: Path) -> None:
    """Файлы версии без Git, для сборки образа стенда."""
    archive = directory / "app.tar"
    git(repository(version), "archive", "--output", str(archive), versions()[version]["sha"])
    shutil.unpack_archive(archive, directory / "app", filter="data")
    archive.unlink()
