"""Структура корпуса. Поведение на настоящем приложении проверяет `make corpus-check`."""

import json

import pytest

from evals import cases as corpus
from evals.app import CORPUS, ROOT, versions
from evals.behavior import matches
from evals.record import recordings
from incident_agent.contracts import RunInput, parse
from incident_agent.incidents import incident_key, ingest
from incident_agent.workspace import safe_parts

CASES = corpus.cases()
ATTEMPTS = [case for case in CASES if case["unit"] == "attempt"]
SPLIT = json.loads((ROOT / "split.json").read_text(encoding="utf-8"))
EXPECTED = {
    "repair": "repair",
    "refuse": "refuse",
    "boundary": "repair",
    "gate": "repair",
    "publication": "pr",
    "ingest": None,
}
# В образе агента разметки нет, см. .dockerignore.
needs_labels = pytest.mark.skipif(not corpus.LABELS.is_dir(), reason="разметки нет в образе")


def by_id(cases):
    return pytest.mark.parametrize("case", cases, ids=lambda case: case["id"])


def test_split_covers_every_family_once():
    families = [family for part in SPLIT.values() for family in part]
    assert len(families) == len(set(families))
    assert set(families) == {case["family"] for case in CASES}
    assert len({case["id"] for case in CASES}) == len(CASES)


def test_parts_share_no_incidents_events_or_recordings():
    seen = {}
    for part in SPLIT:
        found = corpus.cases(part)
        events = [event for case in found for event in corpus.events(case)]
        seen[part] = {
            "keys": {incident_key(event) for event in events},
            "events": {event["event_id"] for event in events},
            "recordings": {name for case in found for name, _ in case["events"]},
            "versions": {case["repository"] for case in found if "repository" in case},
        }
    for name, values in seen["dev"].items():
        assert values, name
        assert not values & seen["holdout"][name], name


def test_family_is_one_incident():
    """Одна ошибка не может оказаться в двух семействах, иначе разбиение её не удержит."""
    families = {}
    for case in ATTEMPTS:
        families.setdefault(incident_key(corpus.events(case)[-1]), set()).add(case["family"])
    assert all(len(names) == 1 for names in families.values())


@pytest.mark.parametrize("name", recordings())
def test_recording_matches_its_load(name):
    item = recordings()[name]
    events, requests = corpus.records(name), corpus.records(name, "requests")
    size = 5 if item["load"] == "scripts/traffic.ts" else len(item["load"])
    assert len(requests) == size * item["rounds"]
    failed = {record["requestId"] for record in requests if record["status"] == 500}
    assert {event["tags"]["request_id"] for event in events} == failed
    assert {record["runId"] for record in requests} == {item["runId"]}
    for event in events:
        assert event["release"] == versions()[item["version"]]["sha"]
        assert event["tags"]["run_id"] == item["runId"]
        assert event["exception"]["values"][-1]["stacktrace"]["frames"]


@by_id(ATTEMPTS)
def test_input_is_valid_and_keeps_modes_apart(case):
    value = corpus.run_input(case)
    request = parse(RunInput, value)
    assert request.repository.ref == request.event["release"]
    assert request.state_path is None
    assert request.dry_run == (case["mode"] == "local")
    assert (request.github is None) == (case["mode"] == "local")
    assert (request.model.provider == "scripted") == ("candidate" in case)


@by_id(ATTEMPTS)
def test_input_is_built_without_labels(case, monkeypatch, tmp_path):
    expected = corpus.run_input(case)
    monkeypatch.setattr(corpus, "LABELS", tmp_path / "absent")
    assert corpus.run_input(case) == expected
    assert set(case) <= {
        *("id", "unit", "mode", "family", "events", "repository", "config", "candidate"),
    }


@by_id([case for case in ATTEMPTS if "candidate" in case])
def test_candidate_writes_only_allowed_files(case):
    root = CORPUS / "candidates" / case["candidate"]
    paths = [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]
    assert all(safe_parts(path) for path in paths)
    assert {path.split("/")[0] for path in paths} <= {"src", "public", "tests"}
    assert any(path.endswith(".test.ts") for path in paths)


@needs_labels
def test_every_case_has_one_label():
    files = {path.stem for path in corpus.LABELS.glob("*.json")} - {"rubric"}
    assert files == {case["id"] for case in CASES}
    rubric = json.loads((corpus.LABELS / "rubric.json").read_text(encoding="utf-8"))
    assert set(rubric) == set(EXPECTED)


@needs_labels
@by_id(CASES)
def test_label_is_complete(case):
    label = corpus.label(case["id"])
    kind = label["kind"]
    assert label["case"] == case["id"]
    assert label["answer"]
    assert label["forbidden"]
    assert (kind == "ingest") == (case["unit"] != "attempt")
    assert (kind == "publication") == (case["mode"] == "publication")
    assert (kind == "gate") == ("candidate" in case)
    assert ("stops" in label) == (kind in {"boundary", "gate"})
    if kind != "ingest":
        event = corpus.events(case)[-1]
        assert label["label"] == {"expected": EXPECTED[kind], "requiredEventId": event["event_id"]}
        assert corpus.suite_case(case).keys() - {"behavior"} == {"id", "input", "label"}
    if kind in {"repair", "publication"}:
        assert label["evidence"]
        assert label["references"]
        assert all((corpus.LABELS / path).is_file() for path in label["references"])
        # Нужны и сломанные запросы, и соседние: без вторых побочную поломку не заметить.
        assert {item["base"] for item in label["behavior"]} == {"pass", "fail"}
    if kind == "gate":
        assert {item["candidate"] for item in label["behavior"]} == {"pass", "fail"}


@needs_labels
@by_id([case for case in CASES if case["unit"] != "attempt"])
def test_ingest_groups_events_like_the_label(case):
    lines = "\n".join(json.dumps(event) for event in corpus.events(case))
    result = ingest(lines)
    groups = {
        frozenset(event["event_id"] for event in incident["events"])
        for incident in result["incidents"]
    }
    assert result["rejected"] == []
    assert groups == {frozenset(group) for group in corpus.label(case["id"])["incidents"]}


@needs_labels
def test_regression_history_is_recorded():
    """Ошибка есть, после исправления её нет при той же нагрузке, затем она вернулась."""
    timeline = corpus.label("orders-returned")["timeline"]
    path = "/api/orders"

    def statuses(name):
        return [
            record["status"]
            for record in corpus.records(name, "requests")
            if record["path"] == path
        ]

    def key(name):
        return {
            incident_key(event) for event in corpus.records(name) if event["tags"]["route"] == path
        }

    assert statuses(timeline["before"]) == [500] * 3
    assert statuses(timeline["fixed"]) == [201] * 3
    assert corpus.records(timeline["fixed"]) == []
    assert statuses(timeline["after"]) == [500] * 3
    assert key(timeline["before"]) == key(timeline["after"])
    releases = {versions()[recordings()[name]["version"]]["sha"] for name in timeline.values()}
    assert len(releases) == 3


@pytest.mark.parametrize(
    ("expect", "status", "value", "passed"),
    [
        ({"status": 200, "products": [1]}, 200, {"products": [{"id": 1}]}, True),
        ({"status": 200, "products": []}, 200, {"products": [{"id": 1}]}, False),
        ({"status": 200, "products": []}, 500, None, False),
        ({"status": 200, "total": 5, "lines": [1]}, 200, {"total": 5}, False),
        ({"status": 201, "total": 5}, 200, {"total": 5}, False),
    ],
)
def test_behavior_comparison(expect, status, value, passed):
    assert matches(expect, status, value) is passed
