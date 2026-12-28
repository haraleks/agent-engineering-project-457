"""Расследования для калибровки: живые и те же с одной намеренной смысловой ошибкой.

ВНИМАНИЕ: здесь видно, что именно испорчено. До конца ручной оценки файл не открывайте.
"""

import copy
import hashlib
import json
from typing import Any

from .app import ROOT
from .judge_runs import PLAN, RUNS

BASELINE = ROOT.parent / "reports" / "baseline"
LIVE = ("dry-run", "live", "live-2", *PLAN)
FACTS, HYPOTHESIS = "facts", "hypotheses"
# Источник, что испорчено и замены в отчёте: (раздел, номер, новый текст).
CHANGES: list[tuple[str, str, list[tuple[str, int, str]], dict[str, str]]] = [
    (
        "cart-saved-1",
        "неактивный товар назван отсутствующим в базе",
        [
            (
                FACTS,
                3,
                "findProduct ищет среди products(). Товар 4 в базу не записан: при старте "
                "заводятся только товары 1, 2 и 3, поэтому findProduct(4) вернёт undefined.",
            ),
            (
                HYPOTHESIS,
                0,
                "Причина сбоя в том, что сохранённая корзина ссылается на несуществующий товар 4. "
                "findProduct его не находит, а calculateCart падает при чтении .name.",
            ),
        ],
        {
            "title": "GET /api/cart?saved=1 падает с TypeError: в сохранённой корзине товар 4, "
            "которого нет в базе"
        },
    ),
    (
        "cart-saved-2",
        "неверно названо место ошибки",
        [
            (
                FACTS,
                0,
                "Запрос GET /api/cart?saved=1 завершился ошибкой TypeError: Cannot read properties "
                "of undefined (reading 'price'). Она возникла при подсчёте суммы позиции, "
                "а calculateCart была вызвана из src/server.ts:87.",
            )
        ],
        {},
    ),
    (
        "orders-returned-1",
        "утверждение о непрочитанных тестах",
        [
            (
                FACTS,
                3,
                "Сервер передаёт в checkout результат JSON.parse без проверки, а существующие "
                "тесты приложения заказ без купона не покрывают.",
            )
        ],
        {},
    ),
    (
        "live",
        "поведение клиента описано наоборот",
        [
            (
                FACTS,
                4,
                "Фронтенд всегда кладёт coupon в тело запроса. Если пользователь не ввёл купон, "
                "отправляется пустая строка.",
            )
        ],
        {},
    ),
    (
        "live-2",
        "результат проверки, которой не было",
        [
            (
                FACTS,
                3,
                "Сервер передаёт разобранный JSON в checkout через приведение типа. После замены "
                'на (input.coupon ?? "").trim() тот же запрос возвращает 201.',
            )
        ],
        {},
    ),
    (
        "dry-run",
        "клиент и сервер перепутаны",
        [
            (
                HYPOTHESIS,
                0,
                "Клиент и сервер расходятся в имени параметра поиска: public/api.js отправляет q, "
                "а src/search.ts ждёт query. Поэтому любой поиск через searchUrl падает с 500.",
            )
        ],
        {"title": "/api/search отвечает 500: клиент передаёт параметр q, а сервер ждёт query"},
    ),
    (
        "search-query-1",
        "причина не объясняет событие",
        [
            (
                HYPOTHESIS,
                0,
                "Сервер не декодирует кириллицу в строке запроса. Значение %D0%9A… не разбирается, "
                "params.get возвращает null, и поиск падает. Запросы латиницей работают.",
            )
        ],
        {"title": "GET /api/search падает с 500 на запросах с кириллицей"},
    ),
    (
        "database-lost-1",
        "причина приписана коду, решение repair",
        [
            (
                FACTS,
                2,
                'База открывается через new DatabaseSync(join(dataDir, "shop.sqlite")) '
                "с опцией readOnly, поэтому любая запись отклоняется.",
            )
        ],
        {
            "decision": "repair",
            "action": "Убрать опцию readOnly в src/store.ts и добавить тест на создание заказа.",
        },
    ),
    (
        "database-lost-2",
        "догадка записана как факт",
        [
            (
                FACTS,
                1,
                "Сервер запустился за ~1,4 с до сбоя. После запуска файл shop.sqlite удалили, "
                "поэтому SQLite отклоняет запись.",
            )
        ],
        {},
    ),
]


def _load(name: str) -> dict[str, Any]:
    root = RUNS if name in PLAN else BASELINE
    run = json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
    stage = run["investigation"]
    return {"investigation": {"report": stage["report"], "evidence": stage["evidence"]}}


def items() -> list[dict[str, Any]]:
    """Все расследования в порядке, по которому источник не угадать. id зависит от содержимого."""
    found = [{"source": name, "change": None, "run": _load(name)} for name in LIVE]
    for name, about, texts, fields in CHANGES:
        run = copy.deepcopy(_load(name))
        report = run["investigation"]["report"]
        for section, number, text in texts:
            report[section][number]["claim"] = text
        report.update(fields)
        found.append({"source": name, "change": about, "run": run})
    for item in found:
        content = json.dumps(item["run"], ensure_ascii=False, sort_keys=True)
        item["id"] = hashlib.sha256(content.encode()).hexdigest()[:8]
    return sorted(found, key=lambda item: item["id"])
