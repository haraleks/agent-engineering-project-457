"""Раннер suite: бюджет, изоляция попыток, остановка, учёт mock и незавершённых попыток."""

import copy
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest

from evals import suite as suites
from evals.executor import ProcessExecutor, usage
from evals.grade import grade
from evals.serve import OPERATIONS
from evals.suite import load, suite
from evals.suite_report import report, summary
from incident_agent.contracts import Refusal
from incident_agent.server import check

from .conftest import CONFIG, EVENT, READ_EVENT, call, make_report, reply, scripted
from .shop import APPLICATION, FIXED_CLIENT, GOOD_TEST, ROOT, STORE, needs_node
from .test_process import wait_until_dead

LIVE = json.loads((ROOT / "reports/baseline/live-2.json").read_text(encoding="utf-8"))
LIVE["stop"] = "DRY_RUN"
FAILED = {"mode": "live", "model": "m", "stop": "CHECKS_FAILED"}
MOCK = {"mode": "mock", "model": "scripted", "stop": "DRY_RUN"}


class FakeExecutor:
    """Вместо агента запускает короткий скрипт с тем же входом, каталогом и выводом."""

    name = "fake"

    def __init__(self, script):
        self.script = script
        self.inputs = []

    def check(self):
        return {"version": "v", "toolsHash": "t"}

    @contextmanager
    def command(self, directory, value):
        self.inputs.append(copy.deepcopy(value))
        yield [sys.executable, "-c", self.script, str(directory)], dict(os.environ)


class Answers(FakeExecutor):
    """Печатает готовый результат запуска."""

    def __init__(self, run):
        super().__init__("import sys; print(open(sys.argv[1] + '/answer.json').read())")
        self.run = run

    @contextmanager
    def command(self, directory, value):
        (directory / "answer.json").write_text(json.dumps(self.run), encoding="utf-8")
        with super().command(directory, value) as prepared:
            yield prepared


@pytest.fixture(autouse=True)
def directory(tmp_path, monkeypatch):
    monkeypatch.setenv("EVALS_VAR_DIR", str(tmp_path / "evals"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    return tmp_path / "evals/suites"


def case(name="search", model=None, **changes):
    return {
        "id": name,
        "input": {
            "repository": {"files": {"src/a.ts": ""}},
            "event": EVENT,
            "model": model or {"provider": "anthropic", "id": "claude-test"},
            **changes,
        },
        "label": {"expected": "repair"},
    }


def body(*cases, **changes):
    return {"cases": list(cases) or [case()], "repeats": 1, **changes}


def test_attempt_budget_keeps_partial_report(directory):
    result = suite(body(repeats=2, maxAttempts=1), Answers(FAILED))
    assert result["stop"] == "ATTEMPT_BUDGET"
    assert [(row["caseId"], row["repeat"]) for row in result["rows"]] == [("search", 0)]
    checkpoint = result.pop("checkpoint")
    assert checkpoint == result
    saved = load(directory / result["suiteId"])
    assert saved == result
    assert "Не начаты: 1 из 2" in report(saved)


def test_every_case_runs_before_repeats():
    result = suite(body(case("a"), case("b"), repeats=2), Answers(FAILED))
    order = [(row["caseId"], row["repeat"]) for row in result["rows"]]
    assert order == [("a", 0), ("b", 0), ("a", 1), ("b", 1)]
    assert result["stop"] == "COMPLETE"
    names = {"version", "model", "configHash", "corpusHash", "labelsHash", "graderHash", "stop"}
    assert names | {"rows", "checkpoint", "toolsHash", "applications"} <= result.keys()


def test_checkpoint_is_saved_after_each_attempt(directory):
    seen = []

    def progress(row):
        state = json.loads(next(directory.glob("*/suite.json")).read_text(encoding="utf-8"))
        seen.append((len(state["rows"]), state["current"], row["repeat"]))

    suite(body(repeats=3), Answers(FAILED), progress)
    assert seen == [(1, None, 0), (2, None, 1), (3, None, 2)]


def test_model_budget_reserves_whole_attempt():
    turns = {"turns": 3, "inputTokens": 10, "outputTokens": 5, "costUsd": None}
    run = {**FAILED, "investigation": turns}
    config = {"maxModelCalls": 5}
    result = suite(body(case(config=config), repeats=5, maxModelCalls=10), Answers(run))
    # После двух попыток осталось 4 обращения, а попытке разрешено 5.
    assert (result["stop"], len(result["rows"])) == ("MODEL_BUDGET", 2)
    assert suite(body(maxModelCalls=39), Answers(run))["rows"] == []


SLEEP = """
import pathlib, sys, time
runs = pathlib.Path(sys.argv[1], "var/runs/r")
runs.mkdir(parents=True)
pathlib.Path(sys.argv[1], "var/work/x").mkdir(parents=True)
lines = ['{"action":"workspace","baseSha":"abc"}', '{"action":"model"}', '{"act']
(runs / "journal.jsonl").write_text("\\n".join(lines))
time.sleep(60)
"""


@pytest.mark.parametrize(
    ("limit", "stop", "reason", "count"),
    [
        ({"maxDurationMs": 700}, "TIME_BUDGET", "SUITE_TIMEOUT", 1),
        ({"attemptTimeoutMs": 700}, "COMPLETE", "ATTEMPT_TIMEOUT", 2),
    ],
)
def test_time_limits_keep_unfinished_attempt(directory, limit, stop, reason, count):
    result = suite(body(repeats=2, **limit), FakeExecutor(SLEEP))
    assert result["stop"] == stop
    assert [row["run"]["stop"] for row in result["rows"]] == [reason] * count
    row = result["rows"][0]
    assert row["run"]["baseSha"] == "abc"
    assert row["usage"] == {
        "modelCalls": 1,
        "complete": False,
        "inputTokens": None,
        "outputTokens": None,
        "costUsd": None,
    }
    quality = summary(result)["quality"]
    assert (quality["started"], quality["successes"], quality["unfinished"]) == (count, 0, count)
    assert not (directory / result["suiteId"] / row["directory"] / "var/work").exists()


def test_crashed_agent_is_a_failure():
    result = suite(body(), FakeExecutor("raise SystemExit(3)"))
    assert result["rows"][0]["run"]["stop"] == "AGENT_CRASHED"
    assert summary(result)["quality"]["rate"] == 0


def test_refused_input_is_a_failure():
    result = suite(body(), Answers({"error": "INVALID_INPUT", "detail": "x"}))
    run = result["rows"][0]["run"]
    assert (run["stop"], run["detail"], run["mode"]) == ("INVALID_INPUT", "x", "live")


def test_quality_counts_only_live_attempts():
    good = suite(body(), Answers(LIVE))
    assert good["rows"][0]["grade"]["success"] is True
    mock = suite(body(case(model=scripted())), Answers(MOCK))
    assert mock["mode"] == "mock"
    assert summary(mock)["quality"]["rate"] is None
    assert "в показатель качества не входят" in report(mock)
    both = {**good, "rows": good["rows"] + mock["rows"]}
    assert summary(both)["quality"]["started"] == 1
    assert summary(both)["mockAttempts"] == 1


def test_unknown_tokens_stay_unknown():
    stage = {"turns": 1, "inputTokens": 7, "outputTokens": 2, "costUsd": None}
    lost = {**stage, "inputTokens": None, "outputTokens": None}
    found = usage({"stop": "DRY_RUN", "investigation": stage, "repair": lost}, [])
    assert (found["modelCalls"], found["inputTokens"], found["costUsd"]) == (2, None, None)
    # До модели дело не дошло: здесь ноль известен.
    assert usage({"stop": "BASE_CHECKS_FAILED"}, [])["inputTokens"] == 0
    first = suite(body(repeats=2), Answers({**FAILED, "investigation": stage}))
    first["rows"][1]["usage"]["inputTokens"] = None
    text = report(first)
    assert "Входные токены: 7 и неизвестно для 1 попыток" in text
    assert "Стоимость, USD: неизвестно" in text


def test_agent_does_not_get_labels_or_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "github-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "other-secret")
    executor = Answers(FAILED)
    given = case(statePath=str(tmp_path / "state.json"))
    given |= {"label": {"expected": "repair", "requiredEventId": "e1"}, "behavior": []}
    suite(body(given), executor)
    assert executor.inputs[0].keys() == {"repository", "event", "model", "dryRun"}
    assert executor.inputs[0]["dryRun"] is True
    for provider, key in (("anthropic", {"ANTHROPIC_API_KEY"}), ("scripted", set())):
        value = {"model": {"provider": provider}, "repository": {}}
        with ProcessExecutor().command(tmp_path, value) as (_, environment):
            names = {"ANTHROPIC_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY"} & environment.keys()
            assert names == key
            assert environment["AGENT_VAR_DIR"] == str(tmp_path / "var")


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"cases": []}, "INVALID_INPUT"),
        ({"repeats": 0}, "INVALID_INPUT"),
        ({"maxAttempts": -1}, "INVALID_INPUT"),
        ({"cases": [case(), case()]}, "INVALID_INPUT"),
        ({"cases": [case() | {"label": {"expected": "yes"}}]}, "INVALID_INPUT"),
        ({"cases": [case() | {"label": {"expected": "pr"}}]}, "LIVE_RUN_SEPARATE"),
        ({"cases": [case(dryRun=False)]}, "LIVE_RUN_SEPARATE"),
        ({"cases": [case(model={"provider": "openai", "id": "m"})]}, "MODEL_KEY_REQUIRED"),
    ],
)
def test_bad_suite_is_refused_before_attempts(directory, change, code):
    with pytest.raises(Refusal, match=code):
        suite(body(**change), Answers(FAILED))
    assert not directory.exists()


def test_hashes_separate_corpus_labels_and_configuration():
    def hashes(**changes):
        value = case(**changes.pop("input", {})) | changes
        result = suite(body(value, maxAttempts=0), Answers(FAILED))
        return tuple(result[name] for name in ("corpusHash", "labelsHash", "configHash"))

    corpus, labels, config = hashes()
    model = {"provider": "anthropic", "id": "other"}
    assert hashes(input={"model": model}) == (corpus, labels, config)
    changed = hashes(input={"config": {"maxTurns": 3}})
    assert changed[:2] == (corpus, labels)
    assert changed[2] != config
    assert hashes(behavior=[])[1] != labels
    assert hashes(input={"event": {**EVENT, "event_id": "e2"}})[0] != corpus


def test_replay_rejects_and_its_failure_is_not_success(monkeypatch):
    given = case() | {"behavior": []}
    monkeypatch.setattr(suites, "replay", lambda *_: {"behavior": ["неверный ответ"]})
    grade = suite(body(given), Answers(LIVE))["rows"][0]["grade"]
    assert (grade["success"], grade["layers"]) == (False, ["records", "replay"])

    def broken(*_):
        raise RuntimeError

    monkeypatch.setattr(suites, "replay", broken)
    result = suite(body(given), Answers(LIVE))
    assert result["rows"][0]["grade"]["success"] is False
    assert summary(result)["quality"]["graderErrors"] == 1

    def stopped(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(suites, "replay", stopped)
    result = suite(body(given, repeats=2), Answers(LIVE))
    assert (result["stop"], len(result["rows"])) == ("INTERRUPTED", 1)


RUNNER = """
import json, os, sys
from pathlib import Path
from evals.suite import suite
from incident_agent.process import handle_termination
from tests.test_suite import FakeExecutor, body
handle_termination()
pid = Path(sys.argv[1])
script = '''
import json, os, sys, time
from pathlib import Path
if sys.argv[1].endswith("-0"):
    print(json.dumps({"mode": "live", "model": "m", "stop": "CHECKS_FAILED"}))
else:
    Path(%r).write_text(str(os.getpid()))
    time.sleep(60)
''' % str(pid)
suite(body(repeats=3), FakeExecutor(script))
"""


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGKILL])
def test_stopped_runner_leaves_readable_report(tmp_path, directory, number):
    pid = tmp_path / "pid"
    runner = subprocess.Popen([sys.executable, "-c", RUNNER, str(pid)], cwd=ROOT)
    deadline = time.monotonic() + 30
    while not (pid.exists() and pid.read_text()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    child = int(pid.read_text())
    try:
        runner.send_signal(number)
        runner.wait(20)
        found = next(directory.iterdir())
        state = load(found)
        text = report(state)
        assert (found / "report.md").read_text(encoding="utf-8") == text
        assert state["rows"][0]["run"]["stop"] == "CHECKS_FAILED"
        # Начатая вторая попытка в знаменателе есть, третья не начиналась.
        assert summary(state)["quality"]["started"] == 2
        assert summary(state)["quality"]["unfinished"] == 2
        assert summary(state)["notStarted"] == 1
        if number == signal.SIGTERM:
            assert (state["stop"], len(state["rows"])) == ("INTERRUPTED", 2)
            wait_until_dead(child)
        else:
            assert (state["stop"], len(state["rows"])) == (None, 1)
            assert "раннер не завершил работу" in text
    finally:
        if number == signal.SIGKILL:
            os.killpg(child, signal.SIGKILL)


# Тест оставляет следы всюду, куда может писать, и падает, если нашёл следы другой попытки.
LITTER = """

const places = [tmpdir(), homedir(), process.cwd(), join(process.cwd(), "var")];
test("starts clean", () => {
  const own = `litter-${process.cwd().replaceAll("/", "_")}`;
  for (const place of places) {
    mkdirSync(place, { recursive: true });
    const foreign = readdirSync(place).filter((name) => name.startsWith("litter-") && name !== own);
    expect(foreign).toEqual([]);
    if (place !== process.cwd()) writeFileSync(join(place, own), "requests");
  }
});
"""
IMPORTS = """import { mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
"""


@needs_node
def test_repeats_start_from_clean_state(directory, monkeypatch):
    monkeypatch.setenv("APP_PNPM_STORE", str(STORE))
    listing = call("list_files", {})
    source = call("read_file", {"path": "public/api.js", "from": 1, "to": 1})
    writes = [
        call("write_file", {"path": "public/api.js", "content": FIXED_CLIENT}),
        call("write_file", {"path": "tests/a.test.ts", "content": IMPORTS + GOOD_TEST + LITTER}),
    ]
    finish = reply(report=make_report())
    model = scripted(reply(READ_EVENT, listing, source), finish, reply(*writes), finish)
    given = case(model=model, repository={"files": APPLICATION}, config=CONFIG)
    # Через HTTP-операцию, как в автопроверке: работает настоящий процесс агента.
    assert OPERATIONS["suite"] is suite
    result = check({"operation": "suite", **body(given, repeats=2, maxAttempts=2)})
    assert result["stop"] == "COMPLETE"
    runs = [row["run"] for row in result["rows"]]
    assert [run["stop"] for run in runs] == ["DRY_RUN", "DRY_RUN"], runs[0].get("detail")
    first, second = ([item["result"] for item in run["investigation"]["trace"]] for run in runs)
    assert first == second
    for name in ("baseSha", "treeSha", "configHash", "toolsHash", "inputHash"):
        assert runs[0][name] == runs[1][name]
    assert runs[0]["runId"] != runs[1]["runId"]
    assert runs[0]["verification"]["runId"] != runs[1]["verification"]["runId"]
    places = {row["directory"] for row in result["rows"]}
    assert len(places) == 2
    root = directory / result["suiteId"]
    assert all(len(list((root / place / "var/runs").iterdir())) == 1 for place in places)
    assert [row["grade"]["success"] for row in result["rows"]] == [False, False]
    assert [row["grade"]["reasons"].keys() for row in result["rows"]] == [{"eligible"}] * 2
    # Единственная причина отказа это mock: сам результат верный и в режиме files.
    assert grade({**runs[0], "mode": "live"}, {"expected": "repair"})["success"] is True
