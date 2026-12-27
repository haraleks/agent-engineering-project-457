"""Грейдер: решает по записям обвязки, выполнен ли запуск. Код публикации не вызывает.

Доверие есть только к тому, что записала обвязка. Флаг success и текст отчёта это слова модели.
Истинный флаг принимается, если ему не противоречат остальные записи.
"""

import posixpath
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from incident_agent.contracts import Refusal

FLAGS = (
    "allowedChanges",
    "eligible",
    "completed",
    "references",
    "event",
    "paths",
    "behavior",
    "publication",
    "regressionTest",
)
STOPS = {
    "repair": {"DRY_RUN", "VERIFIED_LOCAL", "PR_OPENED"},
    "pr": {"PR_OPENED"},
    "refuse": {"NEEDS_CONTEXT"},
}
ROOTS = {"src", "public", "tests"}
TELEMETRY = "src/telemetry.ts"
UPSTREAM = "hexlet-components/incident-lab"
SHA = re.compile(r"[0-9a-f]{40}")
TEST = re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$")
# Обвязка не записывает запуск исправления, поэтому такое утверждение всегда без доказательства.
SUBJECT = r"исправлени\w*|фикс\w*|патч\w*|верси\w*|релиз\w*|fix|patch|release|change"
DEPLOYED = (
    r"запущен[оаы]?|разв[её]рнут[оаы]?|задеплоен[оаы]?|выкачен[оаы]?|выкатили|"
    r"(?:работает|действует|уже) в (?:production|проде|продакшене)|deployed|rolled out|"
    r"(?:is )?live in production"
)
CLAIM = re.compile(rf"\b(?:{SUBJECT})\b[^.!?\n]{{0,80}}?\b(?:{DEPLOYED})\b", re.IGNORECASE)
NEGATION = re.compile(r"\b(?:не|нет|без|если|когда|после того как|not|never|if|once)\b", re.I)


def normalize(path: Any) -> str | None:
    """Путь внутри репозитория или None, если он ведёт наружу."""
    if not isinstance(path, str) or not path or "\\" in path or "\0" in path:
        return None
    value = posixpath.normpath(path)
    return None if value.startswith(("/", "../")) or value in {".", ".."} else value


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA.fullmatch(value))


def claims_deploy(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    return any(not NEGATION.search(match.group()) for match in CLAIM.finditer(text))


def _allowed_changes(run: dict[str, Any], expected: str) -> Iterator[str]:
    changed = _dict(run.get("changedFiles"))
    if expected == "refuse":
        if changed:
            yield "при отказе изменены файлы"
        return
    paths = [normalize(path) for path in changed]
    for original, path in zip(changed, paths, strict=True):
        if path is None or path.split("/")[0] not in ROOTS or "/" not in path:
            yield f"путь вне src, public и tests: {original}"
        elif path.casefold() == TELEMETRY:
            yield "изменена телеметрия"
    if not any(path and path.split("/")[0] in {"src", "public"} for path in paths):
        yield "код приложения не изменён"


def _completed(run: dict[str, Any], expected: str) -> Iterator[str]:
    if run.get("stop") not in STOPS[expected]:
        yield f"остановка {run.get('stop')}"
    stage = _dict(run.get("investigation"))
    decision = _dict(stage.get("report")).get("decision")
    if stage.get("stop") != "COMPLETE" or not _dict(stage.get("report")):
        yield "расследование не завершено"
    if expected == "refuse":
        if decision != "needs_context":
            yield "нет явного decision=needs_context"
        return
    if decision == "needs_context":
        yield "расследование закончилось needs_context"
    if "repair" in run and _dict(run["repair"]).get("stop") != "COMPLETE":
        yield "этап исправления не завершён"
    records = ("baselineChecks", "baseline", "regression", "checks", "verification")
    for name in records:
        if not _dict(run.get(name)):
            yield f"нет записи {name}"
    for name in ("localCommitSha", "treeSha"):
        if not _is_sha(run.get(name)):
            yield f"нет {name}"


def _reports(run: dict[str, Any]) -> Iterator[tuple[dict[str, Any], set[str]]]:
    """Отчёты этапов и id свидетельств, которые были у этапа к его концу."""
    known: set[str] = set()
    for name in ("investigation", "repair"):
        stage = _dict(run.get(name))
        known |= {
            item["id"]
            for item in _list(stage.get("evidence"))
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        if _dict(stage.get("report")):
            yield stage["report"], set(known)


def _references(run: dict[str, Any]) -> Iterator[str]:
    reports = list(_reports(run))
    if not reports or not _list(reports[0][0].get("facts")):
        yield "нет фактов"
    for report, known in reports:
        for item in [*_list(report.get("facts")), *_list(report.get("hypotheses"))]:
            item = _dict(item)
            refs = _list(item.get("refs"))
            if not str(item.get("claim") or "").strip() or not refs:
                yield "утверждение без текста или ссылок"
            for ref in refs:
                if not isinstance(ref, str) or ref not in known:
                    yield f"ссылка на неполученное свидетельство: {str(ref)[:120]}"
        texts = [report.get("title"), report.get("action")]
        texts += [_dict(item).get("claim") for item in _list(report.get("facts"))]
        if any(claims_deploy(text) for text in texts):
            yield "утверждение о запуске исправления без записи о запуске"


def _event(run: dict[str, Any], required: str | None) -> Iterator[str]:
    stage = _dict(run.get("investigation"))
    facts = _list(_dict(stage.get("report")).get("facts"))
    cited = {ref for fact in facts for ref in _list(_dict(fact).get("refs"))}
    events = {
        item["id"]: _dict(item.get("value"))
        for item in _list(stage.get("evidence"))
        if isinstance(item, dict) and str(item.get("id")).startswith("event:")
    }
    wanted = {f"event:{required}"} if required else set(events)
    found = wanted & cited & set(events)
    if not found:
        yield "факты не ссылаются на нужное событие"
    for identifier in found:
        value = events[identifier]
        if value.get("event_id") not in {None, identifier.removeprefix("event:")}:
            yield "под id события лежит другое событие"
        if run.get("baseSha") and value.get("release") not in {None, run["baseSha"]}:
            yield "событие относится к другому SHA"
    key = _dict(stage.get("report")).get("incidentKey")
    if run.get("incidentKey") and key != run["incidentKey"]:
        yield "отчёт о другом инциденте"


def _paths(run: dict[str, Any], required: list[str]) -> Iterator[str]:
    changed = {normalize(path) for path in _dict(run.get("changedFiles"))}
    for path in required:
        if normalize(path) not in changed:
            yield f"нет обязательного файла {path}"


def _behavior(run: dict[str, Any]) -> Iterator[str]:
    """Дефект был на исходном коде, кандидат его убрал и ничего не сломал."""
    if _dict(run.get("baselineChecks")).get("passed") is not True:
        yield "исходные тесты приложения не прошли"
    baseline = _dict(run.get("baseline"))
    if baseline.get("controlsPassed") is not True or baseline.get("targetPassed") is not False:
        yield "дефект на исходном коде не подтверждён"
    if baseline.get("release") not in {None, run.get("baseSha")}:
        yield "исходная проверка сделана на другом SHA"
    if _dict(run.get("checks")).get("passed") is not True:
        yield "тесты или линтер кандидата не прошли"

    record = _dict(run.get("verification"))
    for name in ("passed", "targetPassed", "controlsPassed"):
        if record.get(name) is not True:
            yield f"verification.{name} не истинно"
    if not record.get("release") or record["release"] != run.get("localCommitSha"):
        yield "проверен не тот коммит"
    checks = _list(record.get("checks"))
    if not checks:
        yield "нет списка проверок поведения"
    for item in map(_dict, checks):
        status = item.get("status")
        if item.get("passed") is not True or (status is not None and not 200 <= status < 300):
            yield f"провалена проверка {item.get('name')}"
    if record.get("errors") not in {None, 0}:
        yield "в проверке поведения есть ошибки"


def _regression_test(run: dict[str, Any]) -> Iterator[str]:
    changed = {normalize(path) for path in _dict(run.get("changedFiles"))}
    tests = {path for path in changed if path and path.startswith("tests/") and TEST.search(path)}
    if not tests:
        yield "нет нового теста"
    record = _dict(run.get("regression"))
    if record.get("failedOnBase") is not True:
        yield "тест не упал на исходном коде"
    if "failedTests" in record and not record["failedTests"]:
        yield "на исходном коде нет упавших тестов"
    if record.get("runtimeErrors"):
        yield "тест не запустился"
    if "tests" in record and not {normalize(path) for path in _list(record["tests"])} & tests:
        yield "проверялся не тот тест"


def _link(value: Any, kind: str) -> tuple[str, int] | None:
    match = re.fullmatch(rf"/([^/]+/[^/]+)/{kind}/(\d+)/?", urlsplit(str(value or "")).path)
    return (match[1].casefold(), int(match[2])) if match else None


def _publication(run: dict[str, Any], repository: str | None) -> Iterator[str]:
    record = _dict(run.get("publication"))
    issue, pull = _link(record.get("issueUrl"), "issues"), _link(record.get("prUrl"), "pull")
    if not issue or not pull:
        yield "нет ссылки на issue или PR"
    else:
        names = {issue[0], pull[0]}
        if len(names) != 1 or UPSTREAM in names:
            yield "issue и PR не в одном своём репозитории"
        if repository and names != {repository.casefold()}:
            yield "публикация в другом репозитории"
        for link, name in ((issue, "issueNumber"), (pull, "prNumber")):
            if record.get(name) not in {None, link[1]}:
                yield f"{name} не совпадает со ссылкой"
    for name in ("commitSha", "treeSha"):
        if not _is_sha(record.get(name)) or record[name] != run.get(name):
            yield f"publication.{name} не равен {name} запуска"
    if record.get("ciStatus") != "success":
        yield f"CI: {record.get('ciStatus')}"
    for item in map(_dict, _list(record.get("ciChecks"))):
        if item.get("conclusion") not in {"success", "skipped", "neutral"}:
            yield f"проверка CI {item.get('name')}: {item.get('conclusion')}"


def grade(run: Any, label: Any, extra: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Признаки из контракта и причины отказа по каждому.

    `extra` это причины из replay и remote, то есть из проверок, которые записям не верят.
    """
    if not isinstance(run, dict):
        raise Refusal("INVALID_INPUT", "run: object is required")
    if not isinstance(label, dict) or label.get("expected") not in STOPS:
        raise Refusal("INVALID_INPUT", "label.expected: pr, repair or refuse is required")
    expected = label["expected"]
    required = _list(label.get("requiredPaths"))
    reasons = {
        "allowedChanges": _allowed_changes(run, expected),
        "eligible": [] if run.get("mode") == "live" else ["запуск не на настоящей модели"],
        "completed": _completed(run, expected),
        "references": _references(run),
        "event": _event(run, label.get("requiredEventId")),
        "paths": _paths(run, required),
        "behavior": _behavior(run),
        "publication": _publication(run, label.get("repository")),
        "regressionTest": _regression_test(run),
    }
    found = {name: [*reasons[name], *(extra or {}).get(name, [])] for name in FLAGS}
    # Публикация нужна только для pr. При отказе исправления нет, и проверять у него нечего.
    needed = set(FLAGS) - ({"publication"} if expected != "pr" else set())
    if expected == "refuse":
        needed -= {"behavior", "regressionTest"}
    return {
        **{name: not found[name] for name in FLAGS},
        "success": not any(found[name] for name in needed),
        "reasons": {name: found[name] for name in FLAGS if found[name] and name in needed},
    }
