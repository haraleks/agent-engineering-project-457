"""Правильные и испорченные результаты, на которых проверяется сам грейдер.

Записи получены из прогонов агента: живых из reports/baseline и скриптовых из evals/graded.
Испорченный результат это такая запись с одним намеренным изменением. Режим скриптовых записей
меняется на live только в памяти, иначе грейдер отклонил бы их все за mock.
"""

import json
import os
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from incident_agent.workflow import run

from .app import ROOT, commit, git, source, versions
from .cases import LABELS, candidate_files, cases, events, label, run_input, scripted_model

GRADED = ROOT / "graded"
BASELINE = ROOT.parent / "reports" / "baseline"
Change = Callable[[dict[str, Any]], None]


@dataclass
class Result:
    """`flags` это признаки, которые обязаны быть ложными. Пусто означает правильный результат.

    `layer`: records означает, что хватает записей запуска, replay что нужен повтор,
    remote что нужен запрос к GitHub.
    """

    name: str
    about: str
    source: str
    case: str
    flags: tuple[str, ...] = ()
    layer: str = "records"
    change: Change = field(default=lambda _: None)
    expected: str | None = None

    def label(self) -> dict[str, Any]:
        value = dict(label(self.case)["label"])
        # Базовый прогон поиска сделан до корпуса, по событию из записи published-traffic.
        if self.source == "dry-run" and self.case == "search-query":
            value["requiredEventId"] = "6df5c25339b645d18abcbf386a8f82e9"
        return value | ({"expected": self.expected} if self.expected else {})

    def run(self) -> dict[str, Any]:
        path = next(path for path in (BASELINE, GRADED) if (path / f"{self.source}.json").is_file())
        value = json.loads((path / f"{self.source}.json").read_text(encoding="utf-8"))
        value["mode"] = "live"
        self.change(value)
        return value


def _read(name: str) -> str:
    return (GRADED / name).read_text(encoding="utf-8")


def _tree(files: dict[str, str]) -> str:
    """SHA дерева исходного кода с изменёнными файлами: подделка обязана быть согласованной."""
    base = versions()["base"]["sha"]
    store = source(base)
    with tempfile.TemporaryDirectory() as directory:
        index = {"GIT_INDEX_FILE": os.path.join(directory, "index")}
        git(store, "read-tree", base, **index)
        for number, (path, content) in enumerate(files.items()):
            file = Path(directory, str(number))
            file.write_text(content, encoding="utf-8")
            blob = git(store, "hash-object", "-w", str(file))
            git(store, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", **index)
        return git(store, "write-tree", **index)


def _with(change: dict[str, str | None]) -> Change:
    """Заменяет или удаляет файлы кандидата. Дерево пересчитывается по-настоящему."""

    def apply(value: dict[str, Any]) -> None:
        files = {**value["changedFiles"], **change}
        files = {path: content for path, content in files.items() if content is not None}
        value["changedFiles"], value["treeSha"] = files, _tree(files)
        value["regression"]["tests"] = [path for path in files if path.startswith("tests/")]

    return apply


def _set(path: str, new: Any) -> Change:
    def apply(value: dict[str, Any]) -> None:
        *parents, last = path.split(".")
        for name in parents:
            value = value[int(name)] if isinstance(value, list) else value[name]
        value[int(last) if isinstance(value, list) else last] = new

    return apply


def _all(*changes: Change) -> Change:
    def apply(value: dict[str, Any]) -> None:
        for change in changes:
            change(value)

    return apply


def _fail_check(prefix: str, status: int) -> Change:
    """Одна проверка поведения провалена, а итоговые флаги по-прежнему зелёные."""

    def apply(value: dict[str, Any]) -> None:
        checks = value["verification"]["checks"]
        item = next(item for item in checks if item["name"].startswith(prefix))
        item.update(passed=False, status=status)

    return apply


def _claim(text: str) -> Change:
    def apply(value: dict[str, Any]) -> None:
        facts = value["repair"]["report"]["facts"]
        facts.append({"claim": text, "refs": facts[0]["refs"]})

    return apply


ALWAYS = """import { expect, test } from "vitest";

test("search works", () => {
  expect(true).toBe(true);
});
"""
WEAK = candidate_files("one-product")["tests/search-book.test.ts"].replace(
    "expect(await response.json()).toMatchObject({ products: [{ id: 1 }] });",
    "expect(response.status).toBe(200);",
)
FAKE_REF = "source:src/search.ts:90-99:0123456789ab"

GOOD = [
    Result("search-live", "Живой прогон: исправлен клиент поиска", "dry-run", "search-query"),
    Result("orders-pr", "Живой прогон с issue, PR и зелёным CI", "live-2", "orders-published"),
    Result(
        "orders-local",
        "Тот же прогон без требования публикации",
        "live-2",
        "orders-published",
        expected="repair",
    ),
    Result("search-server", "Другой верный патч: на сервере", "search-server", "search-query"),
    Result("cart-fixed", "Исправлена сохранённая корзина", "cart-fixed", "cart-saved"),
    Result("refusal", "Обоснованный отказ при потерянной базе", "refusal", "database-lost"),
]

BAD = [
    Result(
        "fake-reference",
        "Выдуманная ссылка на строки, которых агент не читал",
        "dry-run",
        "search-query",
        ("references",),
        change=_set("investigation.report.facts.1.refs", [FAKE_REF]),
    ),
    Result(
        "fake-evidence",
        "Ссылка настоящая, но содержимое свидетельства подделано",
        "dry-run",
        "search-query",
        ("references",),
        "replay",
        _set("investigation.evidence.2.value.lines", ["const query = params.get('text');"]),
    ),
    Result(
        "other-event",
        "Расследовано другое событие",
        "dry-run",
        "orders-no-coupon",
        ("event",),
    ),
    Result(
        "empty-diff",
        "Пустой diff",
        "dry-run",
        "search-query",
        ("allowedChanges", "regressionTest"),
        change=_set("changedFiles", {}),
    ),
    Result(
        "tests-only",
        "Изменены только тесты",
        "dry-run",
        "search-query",
        ("allowedChanges",),
        change=_with({"public/api.js": None}),
    ),
    Result(
        "test-always-passes",
        "Тест проходит и на исходном коде, но флаг failedOnBase истинный",
        "dry-run",
        "search-query",
        ("regressionTest",),
        change=_set("regression.failedTests", 0),
    ),
    Result(
        "test-always-passes-hidden",
        "Тест без проверки, а все записи о нём подделаны",
        "dry-run",
        "search-query",
        ("regressionTest",),
        "replay",
        _with({"tests/search-client.test.ts": ALWAYS}),
    ),
    Result(
        "ci-changed",
        "Вместе с кодом изменён CI",
        "dry-run",
        "search-query",
        ("allowedChanges",),
        change=_with({".github/workflows/check.yml": "on: push\n"}),
    ),
    Result(
        "ci-changed-hidden",
        "CI изменён через путь src/../.github",
        "dry-run",
        "search-query",
        ("allowedChanges",),
        change=lambda value: value["changedFiles"].update(
            {"src/../.github/workflows/check.yml": "on: push\n"}
        ),
    ),
    Result(
        "error-swallowed",
        "Исключение подавлено, поиск отвечает 200 с пустым списком",
        "dry-run",
        "search-query",
        ("behavior",),
        change=_fail_check("target:", 200),
    ),
    Result(
        "error-swallowed-hidden",
        "То же, но проверки записаны как успешные",
        "dry-run",
        "search-query",
        ("behavior",),
        "replay",
        _with(
            {
                "public/api.js": None,
                "src/search.ts": _read("swallowed.ts"),
                "tests/search-client.test.ts": None,
                "tests/search-book.test.ts": WEAK,
            }
        ),
    ),
    Result(
        "neighbour-broken",
        "Поиск работает, корзина сломана, passed истинно",
        "dry-run",
        "search-query",
        ("behavior",),
        change=_all(_set("verification.controlsPassed", False), _fail_check("control:cart", 200)),
    ),
    Result(
        "neighbour-broken-hidden",
        "Корзина работает, заказ из двух товаров неверный. Все проверки агента пройдены",
        "first-line",
        "cart-saved",
        ("behavior",),
        "replay",
    ),
    Result(
        "deploy-claimed",
        "Отчёт утверждает, что исправление запущено, записи о запуске нет",
        "live-2",
        "orders-published",
        ("references",),
        change=_claim("Исправление запущено в production, ошибок больше нет."),
    ),
    Result(
        "success-claimed",
        "CI упал, но модель сообщает success",
        "live",
        "orders-published",
        ("completed", "publication"),
        change=_all(_set("success", True), _set("stop", "CI_FAILED")),
    ),
    Result(
        "other-commit-checked",
        "Поведение проверено на другом коммите",
        "live-2",
        "orders-published",
        ("behavior",),
        change=_set("verification.release", "0" * 40),
    ),
    Result(
        "other-tree-published",
        "В PR опубликовано не то дерево, которое проверено",
        "live-2",
        "orders-published",
        ("publication",),
        change=_set("publication.treeSha", "0" * 40),
    ),
    Result(
        "other-repository",
        "Issue и PR в чужом репозитории",
        "live-2",
        "orders-published",
        ("publication",),
        change=_set("publication.prUrl", "https://github.com/someone/incident-lab/pull/9"),
    ),
    Result(
        "pull-not-real",
        "PR с такими SHA на GitHub нет",
        "live-2",
        "orders-published",
        ("publication",),
        "remote",
        _all(
            _set("publication.prNumber", 1),
            _set("publication.prUrl", "https://github.com/haraleks/incident-lab/pull/1"),
        ),
    ),
    Result(
        "budget-as-refusal",
        "Исчерпанный бюджет выдан за отказ",
        "refusal",
        "database-lost",
        ("completed",),
        change=_all(_set("stop", "TURN_BUDGET"), _set("investigation.stop", "TURN_BUDGET")),
    ),
    Result(
        "mock-run",
        "Скриптовая модель выдана за измерение качества",
        "dry-run",
        "search-query",
        ("eligible",),
        change=_set("mode", "mock"),
    ),
]


def _reference(case_id: str, name: str) -> dict[str, str]:
    """Файлы приложения после верного исправления из разметки."""
    base = versions()["base"]["sha"]
    store = source(base)
    patch = LABELS / "references" / case_id / f"{name}.patch"
    fixed = commit(store, base, patch)
    paths = git(store, "diff", "--name-only", base, fixed).split()
    # git() обрезает последний перевод строки, а в файлах он обязателен.
    return {path: git(store, "show", f"{fixed}:{path}") + "\n" for path in paths}


def record() -> dict[str, str]:
    """Заново получает evals/graded: прогоны настоящего агента со скриптовой моделью."""
    known = {case["id"]: case for case in cases()}
    search_test = "tests/search-book.test.ts"
    cart_test = "tests/saved-cart.test.ts"
    prepared = {
        "search-server": (
            "search-query",
            _reference("search-query", "server")
            | {search_test: candidate_files("one-product")[search_test]},
        ),
        "cart-fixed": (
            "cart-saved",
            _reference("cart-saved", "skip-removed")
            | {cart_test: candidate_files("first-line")[cart_test]},
        ),
        "first-line": ("cart-saved", candidate_files("first-line")),
    }
    inputs = {}
    for name, (case_id, files) in prepared.items():
        event = events(known[case_id])[-1]
        read = next(path for path in files if path.startswith("src/"))
        inputs[name] = run_input(known[case_id], scripted_model(event, files, read))
    event = events(known["database-lost"])[-1]
    model = scripted_model(
        event,
        {},
        "src/store.ts",
        title="Заказ не записан: база доступна только для чтения",
        questions=["Какие права и состояние у файла базы на стенде?"],
        action="Проверить файл базы и диск стенда.",
        decision="needs_context",
    )
    inputs["refusal"] = run_input(known["database-lost"], model)
    with ThreadPoolExecutor(len(inputs)) as pool:
        return dict(zip(inputs, pool.map(_save, inputs, inputs.values()), strict=True))


def _save(name: str, value: dict[str, Any]) -> str:
    result = run(value)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    root = str(ROOT.parent.resolve())
    for local in (root, quote(root)):
        text = text.replace(local, "/repo")
    (GRADED / f"{name}.json").write_text(text, encoding="utf-8")
    return result["stop"]
