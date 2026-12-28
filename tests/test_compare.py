"""compare: пары, отказы, интервал по случаям. Версии экспериментов и правило выбора."""

import copy
import json
import shutil

import pytest

from evals import candidate, experiment
from evals.cases import LABELS
from evals.compare import compare, interval
from evals.experiment import choice, decide, difference
from evals.provenance import PROJECT
from evals.serve import OPERATIONS
from evals.signals import SIGNALS
from incident_agent.contracts import Refusal
from incident_agent.server import check


def row(case, repeat, success, **usage):
    spent = {"modelCalls": 5, "inputTokens": 100, "outputTokens": 10, "costUsd": None} | usage
    return {
        "caseId": case,
        "repeat": repeat,
        "run": {"mode": "live", "model": "m", "stop": "DRY_RUN"},
        "grade": {"success": success, "completed": True},
        "usage": spent,
        "durationMs": 1000,
    }


def state(outcomes, **changes):
    rows = [
        row(case, repeat, bool(value))
        for case, values in outcomes.items()
        for repeat, value in enumerate(values)
    ]
    hashes = {"corpusHash": "c", "labelsHash": "l", "graderHash": "g"}
    return {**hashes, "version": "v", "model": "m", "rows": rows, "stop": "COMPLETE", **changes}


# Пример из examples/experiment-report.md: одна победа и две регрессии на девяти парах.
LEFT = state({"search": [1, 1, 1], "cart": [1, 1, 0], "order": [1, 0, 0]})
RIGHT = state({"search": [1, 0, 0], "cart": [1, 1, 1], "order": [0, 0, 1]})


def test_compare_counts_pairs():
    right = state({"search": [1, 0, 0], "cart": [1, 1, 1], "order": [1, 0, 0]})
    assert "compare" in OPERATIONS
    result = check({"operation": "compare", "left": LEFT, "right": right})
    assert (result["count"], result["cases"]) == (9, 3)
    assert (result["wins"], result["regressions"]) == (1, 2)
    assert result["delta"] == pytest.approx(-1 / 9)
    low, high = result["interval95"]
    assert low <= result["delta"] <= high
    assert [low, high] == [pytest.approx(-2 / 3), pytest.approx(1 / 3)]
    assert result["seed"] == compare(LEFT, right)["seed"]
    assert compare(LEFT, right) == result
    pair = result["pairs"][0]
    assert (pair["caseId"], pair["repeat"], pair["outcome"]) == ("cart", 0, "same")
    assert pair["left"]["inputTokens"] == 100
    assert pair["left"]["durationMs"] == 1000
    assert pair["left"]["costUsd"] is None


def test_order_of_rows_does_not_matter():
    shuffled = {**RIGHT, "rows": RIGHT["rows"][::-1]}
    assert compare(LEFT, shuffled) == compare(LEFT, RIGHT)


def test_contract_rows_without_usage():
    """Строка по контракту содержит только caseId, repeat, run и grade."""
    left = copy.deepcopy(LEFT)
    for item in left["rows"]:
        del item["usage"], item["durationMs"]
        item["run"] |= {
            "durationMs": 7,
            "investigation": {"inputTokens": 3, "outputTokens": 1, "costUsd": None},
            "repair": {"inputTokens": None, "outputTokens": 2, "costUsd": None},
        }
    side = compare(left, RIGHT)["pairs"][0]["left"]
    assert (side["durationMs"], side["inputTokens"], side["outputTokens"]) == (7, None, 3)


def changed(edit):
    value = copy.deepcopy(RIGHT)
    edit(value)
    return value


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (lambda s: s.update(corpusHash="other"), "VERSION_MISMATCH"),
        (lambda s: s.update(labelsHash="other"), "VERSION_MISMATCH"),
        (lambda s: s.update(graderHash="other"), "VERSION_MISMATCH"),
        (lambda s: s.pop("graderHash"), "INVALID_INPUT"),
        (lambda s: s["rows"].pop(), "MISSING_PAIR"),
        (lambda s: s["rows"].append(row("new", 0, True)), "MISSING_PAIR"),
        (lambda s: s["rows"].append(s["rows"][0]), "DUPLICATE_PAIR"),
        (lambda s: s["rows"][0]["run"].update(mode="mock"), "MOCK_IS_NOT_QUALITY"),
        (lambda s: s.update(mode="mock"), "MOCK_IS_NOT_QUALITY"),
        (lambda s: s["rows"][0]["grade"].pop("success"), "INVALID_INPUT"),
        (lambda s: s["rows"][0].update(repeat=True), "INVALID_INPUT"),
        (lambda s: s.update(rows=[]), "INVALID_INPUT"),
        (lambda s: s.update(current={"caseId": "cart", "repeat": 3}), "UNFINISHED_SUITE"),
    ],
)
def test_compare_refuses(edit, code):
    for sides in ((LEFT, changed(edit)), (changed(edit), LEFT)):
        with pytest.raises(Refusal, match=code):
            compare(*sides)
    with pytest.raises(Refusal, match="INVALID_INPUT"):
        compare(None, RIGHT)


def test_interval_resamples_whole_cases():
    # Три одинаковых повтора одного случая это одно наблюдение, а не три.
    assert interval([[1, 1, 1], [0, 0, 0]]) == [0, 1]
    assert interval([[1, 1, 1]]) == [1, 1]
    assert interval([[1, 0], [0, 1]]) == [0.5, 0.5]


def result(wins=0, regressions=0, low=0.0):
    return {"wins": wins, "regressions": regressions, "interval95": [low, 1.0]}


FEWER = {"interval95": [-0.8, -0.2]}
SAME = {"interval95": [-0.8, 0.0]}
TOKENS = {"left": 100.0, "delta": 5.0}


@pytest.mark.parametrize(
    ("compared", "signal", "tokens", "accepted"),
    [
        (result(), FEWER, TOKENS, True),
        (result(wins=2, low=0.1), SAME, None, True),
        (result(), SAME, TOKENS, False),
        (result(), FEWER, {"left": 100.0, "delta": 5.1}, False),
        (result(), FEWER, None, False),
        (result(wins=2, regressions=1), FEWER, TOKENS, False),
        (result(regressions=1), FEWER, TOKENS, False),
    ],
)
def test_decision_rule(compared, signal, tokens, accepted):
    assert (decide(compared, signal, tokens) == []) is accepted


def test_choice_takes_one_version():
    def found(accepted, delta, tokens):
        spent = {"inputTokens": {"delta": tokens}}
        return {"accepted": accepted, "compare": {"delta": delta}, "spent": spent}

    assert choice({"a": found(False, 0.5, -9), "b": found(False, 0, 0)}) == "base"
    assert choice({"a": found(True, 0, -5), "b": found(True, 0, -9)}) == "b"
    assert choice({"a": found(True, 0.1, 5), "b": found(True, 0, -9)}) == "a"


def test_difference_skips_unknown_pairs():
    left = [row("a", 0, True), row("a", 1, True, inputTokens=None), row("b", 0, True)]
    right = [row("a", 0, True, inputTokens=60), row("a", 1, True), row("b", 0, True)]
    found = difference(left, right, lambda item: item["usage"]["inputTokens"])
    assert (found["pairs"], found["unknown"], found["delta"]) == (2, 1, -20)
    assert found["interval95"] == [-40, 0]
    assert difference(left, right, lambda _: None) is None


def test_signals():
    def run(checks=(), errors=(), outputs=(), limit=False):
        trace = [{"name": "run_checks", "result": {"data": {"output": text}}} for text in outputs]
        reads = [{"name": "read_file", "result": {"error": "LINE_LIMIT"}}] if limit else []
        hypotheses = [{"check": text} for text in checks]
        report = {"hypotheses": hypotheses}
        return {
            "investigation": {"report": report, "validationErrors": [*errors], "trace": reads},
            "repair": {"trace": trace},
        }

    good = "Отправить GET /api/search?q=a и ждать 200"
    weak, unconfirmed, limit = SIGNALS.values()
    assert weak(run([good])) is False
    assert weak(run([good, "x"])) is True
    assert weak(run([good], ["INVALID_REPORT"])) is True
    assert weak(run([good], ["UNKNOWN_EVIDENCE"])) is False
    assert unconfirmed(run(outputs=["ДЕФЕКТ НЕ ПОДТВЕРЖДЁН: …", "Новые тесты падают"])) is True
    assert unconfirmed(run(outputs=["Новые тесты падают"])) is False
    assert unconfirmed({"investigation": {}}) is None
    assert limit(run(limit=True)) is True
    assert [found({"stop": "AGENT_CRASHED"}) for found in SIGNALS.values()] == [None] * 3


def test_manifests_differ_only_by_patch():
    base, *others = [candidate.manifest(name) for name in candidate.names()]
    assert base["id"] == "base"
    assert len(others) == 2
    for item in others:
        assert {base[key] == item[key] for key in ("baseCommit", "model", "configHash")} == {True}
        assert item["signal"] in SIGNALS
        patch = (candidate.CANDIDATES / item["id"] / "agent.patch").read_text(encoding="utf-8")
        assert patch.count("+++ b/") == 1


@pytest.mark.skipif(
    not (shutil.which("git") and (PROJECT / ".git").exists()), reason="нужна история Git"
)
def test_candidate_code_matches_manifest(tmp_path):
    base = candidate.manifest("base")["baseCommit"]
    try:
        candidate._git("cat-file", "-e", f"{base}^{{commit}}")
    except RuntimeError:
        pytest.skip("в неглубоком клоне нет базового коммита")
    for name in candidate.names():
        assert candidate.apply(name, tmp_path) == candidate.manifest(name)["agentHash"]


def test_saved_runs_are_refused_after_corpus_change(monkeypatch):
    now = {"corpusHash": "c", "labelsHash": "l", "graderHash": "g"}
    monkeypatch.setattr(experiment, "current", lambda _: now)
    found = candidate.manifest("base")
    good = state({"a": [1]}, version=found["agentHash"], model=found["model"])
    good["configHash"] = found["configHash"]
    assert experiment.checked(good, "base", "dev") is good
    for field in (*now, "version", "model", "configHash"):
        with pytest.raises(Refusal, match="VERSION_MISMATCH"):
            experiment.checked({**good, field: "other"}, "base", "dev")


def test_report_tables(monkeypatch):
    def full(outcomes):
        found = state(outcomes, mode="live", current=None, budget={"planned": 9})
        for item in found["rows"]:
            item["run"]["investigation"] = {"report": {"hypotheses": []}, "validationErrors": []}
        return json.loads(json.dumps(found))

    left = full({"search": [1, 1, 1], "cart": [1, 1, 0]})
    right = full({"search": [1, 1, 0], "cart": [1, 1, 1]})
    results = {"check-rule": experiment.evaluate(left, right, "weakCheck")}
    text = experiment.tables({"base": left, "check-rule": right}, results)
    assert "| Всего | 5 из 6 | 5 из 6 |" in text
    assert "| Победы, регрессии | 1, 1 |" in text
    assert "`unconfirmedTest` | 0 | | | неизвестно" in text
    assert "Итоговая версия: `base`." in text


@pytest.mark.skipif(not LABELS.is_dir(), reason="в образе нет разметки")
def test_committed_comparison_matches_saved_runs():
    """Отчёт построен по лежащим рядом прогонам, а корпус и грейдер с тех пор прежние."""
    states = {name: experiment.saved(name) for name in candidate.names()}
    results = {
        name: experiment.evaluate(states["base"], states[name], candidate.manifest(name)["signal"])
        for name in list(states)[1:]
    }
    kept = json.loads((experiment.REPORTS / "comparison.json").read_text(encoding="utf-8"))
    assert kept == {"chosen": choice(results), "experiments": results}
    text = (experiment.REPORTS / "comparison.md").read_text(encoding="utf-8")
    assert text == experiment.tables(states, results)
