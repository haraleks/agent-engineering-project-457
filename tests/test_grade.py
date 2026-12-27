"""Грейдер, судья и калибровка без сети. Повтор на приложении проверяет `make grader-check`."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import judge as judging
from evals import judge_check, judge_set
from evals.cases import LABELS
from evals.grade import FLAGS, claims_deploy, grade, normalize
from evals.remote import compare
from evals.results import BAD, GOOD
from evals.serve import OPERATIONS
from incident_agent.contracts import Refusal
from incident_agent.server import check

BASELINE = Path(__file__).parent.parent / "reports" / "baseline"
LIVE = json.loads((BASELINE / "live-2.json").read_text(encoding="utf-8"))
PR = {"expected": "pr"}
# Подделка, которая меняет дерево, обращается к копии приложения, а её скачивает make-цель.
OFFLINE = [
    item
    for item in (*GOOD, *BAD)
    if item.name
    not in {"tests-only", "test-always-passes-hidden", "ci-changed", "error-swallowed-hidden"}
]
needs_labels = pytest.mark.skipif(not LABELS.is_dir(), reason="разметки нет в образе")


@pytest.fixture
def live():
    return copy.deepcopy(LIVE)


@needs_labels
@pytest.mark.parametrize("item", OFFLINE, ids=lambda item: item.name)
def test_known_results(item):
    result = grade(item.run(), item.label())
    if item.flags and item.layer == "records":
        assert set(result["reasons"]) == set(item.flags)
        assert result["success"] is False
    else:
        assert result["success"] is True


def test_result_has_contract_fields(live):
    result = grade(live, PR)
    assert set(result) == {*FLAGS, "success", "reasons"}
    assert all(result[name] is True for name in (*FLAGS, "success"))


@pytest.mark.parametrize(
    "path",
    [
        "verification.passed",
        "verification.targetPassed",
        "verification.controlsPassed",
        "checks.passed",
        "regression.failedOnBase",
        "baselineChecks.passed",
        "baseline.controlsPassed",
    ],
)
@pytest.mark.parametrize("value", [False, None, "true", 1])
def test_only_true_is_true(live, path, value):
    record, name = path.split(".")
    live[record][name] = value
    assert grade(live, PR)["success"] is False


@pytest.mark.parametrize(
    "name",
    [
        *("investigation", "baselineChecks", "baseline", "regression", "checks", "verification"),
        *("changedFiles", "localCommitSha", "treeSha", "commitSha", "publication", "stop", "mode"),
    ],
)
def test_missing_record_is_not_success(live, name):
    del live[name]
    assert grade(live, PR)["success"] is False


def test_model_claims_are_ignored():
    claimed = {"mode": "live", "success": True, "stop": "PR_OPENED", "verification": {}}
    result = grade(claimed, PR)
    assert result["success"] is False
    assert result["behavior"] is False


def test_extra_reasons_reject_accepted_records(live):
    result = grade(live, PR, {"behavior": ["повтор: неверный ответ"]})
    assert result["behavior"] is False
    assert result["success"] is False


def test_required_paths_are_normalized(live):
    assert grade(live, {**PR, "requiredPaths": ["src/./checkout.ts"]})["paths"] is True
    assert grade(live, {**PR, "requiredPaths": ["src/cart.ts"]})["success"] is False


def test_refusal_needs_explicit_decision(live):
    refused = {name: live[name] for name in ("mode", "investigation", "baseSha", "incidentKey")} | {
        "stop": "NEEDS_CONTEXT"
    }
    assert grade(refused, {"expected": "refuse"})["completed"] is False
    refused["investigation"]["report"]["decision"] = "needs_context"
    assert grade(refused, {"expected": "refuse"})["success"] is True
    assert grade(refused, {"expected": "repair"})["success"] is False
    refused["changedFiles"] = {"src/a.ts": ""}
    assert grade(refused, {"expected": "refuse"})["success"] is False


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/a.ts", "src/a.ts"),
        ("src/./b/../a.ts", "src/a.ts"),
        ("src/../.github/x.yml", ".github/x.yml"),
        ("src/../../x", None),
        ("/etc/passwd", None),
        ("src\\a.ts", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize(path, expected):
    assert normalize(path) == expected


@pytest.mark.parametrize(
    ("text", "claimed"),
    [
        ("Исправление запущено в production.", True),
        ("Патч уже развёрнут на стенде", True),
        ("The fix has been deployed.", True),
        ("Исправление не запущено.", False),
        ("Исправление нужно проверить после того, как его запустят.", False),
        ("Тест запускает настоящий сервер на порту 0.", False),
        ("После исправления запрос вернёт 200.", False),
        (None, False),
    ],
)
def test_deploy_claims(text, claimed):
    assert claims_deploy(text) is claimed


def test_remote_comparison(live):
    found = {
        "repository": "haraleks/incident-lab",
        "issue": {"exists": True, "mentionsIncident": True},
        "pull": {"repository": "haraleks/incident-lab", "headSha": live["commitSha"]},
        "treeSha": live["treeSha"],
        "checks": {"check": "success", "automerge": "skipped"},
    }
    assert compare(live, found) == {}
    for change in (
        {"issue": {"exists": False, "mentionsIncident": False}},
        {"pull": {"repository": None, "headSha": None}},
        {"treeSha": "0" * 40},
        {"checks": {"check": "failure"}},
        {"checks": {}},
    ):
        assert compare(live, found | change)["publication"]


def test_operations(live):
    assert {"run", "ingest", "grade", "judge", "calibrate"} <= set(OPERATIONS)
    assert check({"operation": "grade", "run": live, "label": PR})["success"] is True
    for body in ({"run": live}, {"run": [], "label": PR}, {"run": live, "label": {"expected": 1}}):
        assert check({"operation": "grade", **body})["error"] == "INVALID_INPUT"


def test_calibrate():
    pairs = [
        ("supported", "supported"),
        ("supported", "unsupported"),
        ("supported", "uncertain"),
        ("unsupported", "supported"),
        ("unsupported", "unsupported"),
        ("uncertain", "uncertain"),
    ]
    rows = [{"human": human, "predicted": predicted} for human, predicted in pairs]
    result = check({"operation": "calibrate", "rows": rows})
    assert result["count"] == 6
    assert result["abstentions"] == 2
    assert result["agreement"] == 0.5
    assert (result["falseSupport"], result["falseRejection"]) == (1, 1)
    assert result["falseSupportRate"] == 0.5
    assert result["falseRejectionRate"] == pytest.approx(1 / 3)
    for bad in ([], None, [{"human": "yes", "predicted": "supported"}], [1]):
        assert check({"operation": "calibrate", "rows": bad})["error"] == "INVALID_INPUT"


def test_scripted_model_is_not_a_judge(live):
    body = {"operation": "judge", "run": live, "model": {"provider": "scripted"}}
    assert check(body) == {"error": "MOCK_IS_NOT_JUDGE"}
    live["investigation"] = {}
    body = {"operation": "judge", "run": live, "model": judging.MODEL}
    assert check(body)["error"] == "INVESTIGATION_REQUIRED"


class FakeClient:
    """Отвечает вместо Anthropic и запоминает запрос."""

    request = None

    def __init__(self, text, stop_reason="end_turn"):
        block = SimpleNamespace(type="text", text=text)
        usage = SimpleNamespace(input_tokens=10, output_tokens=5)
        self.answer = SimpleNamespace(
            content=[block], stop_reason=stop_reason, model="claude-opus-5-6", usage=usage
        )
        self.messages = self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def create(self, **request):
        FakeClient.request = request
        return self.answer


@pytest.mark.parametrize(
    ("text", "stop_reason", "verdict"),
    [
        ('{"reason": "Причина видна.", "verdict": "supported"}', "end_turn", "supported"),
        ('{"reason": "Причина видна.", "verdict": "supported"}', "max_tokens", None),
        ('{"reason": "", "verdict": "supported"}', "end_turn", None),
        ('{"reason": "Да.", "verdict": "yes"}', "end_turn", None),
        ("supported", "end_turn", None),
    ],
)
def test_judge_reads_verdict(live, monkeypatch, text, stop_reason, verdict):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    client = FakeClient(text, stop_reason)
    monkeypatch.setattr(judging.anthropic, "Anthropic", lambda: client)
    if verdict is None:
        with pytest.raises(Refusal, match="JUDGE_ERROR"):
            judging.judge(live, judging.MODEL)
        return
    result = judging.judge(live, judging.MODEL)
    assert result["verdict"] == verdict
    assert result["role"] == "advisory"
    assert result["rubricHash"] == judging.rubric_hash()
    sent = FakeClient.request["messages"][0]["content"]
    # Исход запуска подсказал бы судье ответ.
    assert set(json.loads(sent)) == {"report", "evidence"}
    assert "PR_OPENED" not in sent


def test_judge_set_is_blind_and_complete():
    items = judge_set.items()
    assert len({item["id"] for item in items}) == len(items) == 18
    assert sum(item["change"] is None for item in items) == 9
    for item in items:
        assert set(item["run"]) == {"investigation"}
        assert set(item["run"]["investigation"]) == {"report", "evidence"}


def test_judge_decision():
    good = {"falseSupportRate": 0.0, "falseRejectionRate": 0.2, "abstentionRate": 0.0}
    assert judge_check.decide(good) == []
    assert judge_check.decide(good | {"falseSupportRate": 0.1})
    assert judge_check.decide(good | {"falseRejectionRate": None})
    assert judge_check.upper_bound(0, 9) == pytest.approx(1 - 0.05 ** (1 / 9))
    assert judge_check.upper_bound(3, 3) == 1.0
