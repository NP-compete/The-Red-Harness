"""The two sides of the AppWorld comparison, without paying either."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[3] / "benchmarks/appworld/runner.py"

#: Answers like `claude -p --output-format json`, and logs how it was called.
FAKE_CLAUDE = """#!{python}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([sys.argv[1:], sys.stdin.read()]) + "\\n")
print(json.dumps({{"session_id": "s-1", "result": "done", "total_cost_usd": 0.5,
    "usage": {{"input_tokens": 3, "cache_read_input_tokens": 7, "output_tokens": 2}}}}))
"""


@pytest.fixture(scope="module")
def runner():
    spec = importlib.util.spec_from_file_location("appworld_runner", RUNNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)
    sys.modules.pop("protocol", None)
    sys.path.remove(str(RUNNER.parent))


def test_claude_code_keeps_one_session_and_adds_up_what_it_spent(
    runner, tmp_path, monkeypatch
):
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE.format(python=sys.executable))
    fake.chmod(0o755)
    log = tmp_path / "log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setattr(runner, "CLAUDE", str(fake))

    agent = runner.ClaudeCode("t", "some-model")
    assert agent.ask("first", 30) == "done"
    agent.ask("second", 30)

    (one, said), (two, _) = map(json.loads, log.read_text().splitlines())
    assert said == "first"
    assert "--resume" not in one
    assert two[two.index("--resume") + 1] == "s-1"
    assert one[one.index("--tools") + 1] == ""
    assert "--safe-mode" in one
    assert (agent.spent.tokens_in, agent.spent.tokens_out) == (20, 4)
    # The CLI reports the session's total, not the turn's.
    assert agent.spent.cost == 0.5


def test_a_claude_that_cannot_start_is_an_error_not_an_answer(
    runner, tmp_path, monkeypatch
):
    broken = tmp_path / "claude"
    broken.write_text("#!/bin/sh\necho 'not signed in' >&2\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setattr(runner, "CLAUDE", str(broken))
    with pytest.raises(OSError, match="not signed in"):
        runner.ClaudeCode("t", "").ask("hi", 30)


def test_the_flat_opening_ends_on_the_real_task(runner):
    turns = runner.conversation("Pay Ana back.", {"first_name": "Bo"}, "[]")
    flat = runner.as_one_message(turns)
    assert flat.endswith(turns[-1].content)
    assert "Pay Ana back." in flat[flat.index("</example>") :]


def _results(path, passed):
    rows = [
        {"task_id": str(i), "passed": won, "opening": "flat"}
        for i, won in enumerate(passed)
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_a_small_gap_is_called_what_it_is(runner, tmp_path):
    a = _results(tmp_path / "a", [True, True, True, None])
    b = _results(tmp_path / "b", [True, False, True, True])
    said = runner.compare(a, b)
    assert "3 task(s) scored in both" in said
    assert "1 vs 0, p = 1.000" in said
    assert "does not show that either is better" in said


def test_a_large_gap_is_not_hedged(runner, tmp_path):
    a = _results(tmp_path / "a", [True] * 8)
    b = _results(tmp_path / "b", [False] * 8)
    said = runner.compare(a, b)
    assert "p = 0.008" in said
    assert "does not show" not in said
