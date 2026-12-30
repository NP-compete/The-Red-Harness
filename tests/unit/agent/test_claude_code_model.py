"""Claude Code as the engine, with a stand-in for the command."""

import json
import sys

import pytest
from agent.src.agent.claude_code_model import ClaudeCodeModel, _sessions
from agent.src.agent.config.model import parse_model_config
from agent.src.agent.provider_factory import create_model_from_spec
from agent.src.exceptions import LLMError
from agent.src.settings import settings
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool

FAKE = """#!{python}
import json, os, sys
argv = sys.argv[1:]
system = open(argv[argv.index("--system-prompt-file") + 1]).read()
json.dump({{"argv": argv, "stdin": sys.stdin.read(), "system": system,
    "env": sorted(os.environ)}}, open({log!r}, "w"))
print({reply!r})
"""


@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


@pytest.fixture
def answering(tmp_path):
    _sessions.clear()

    def _make(**reply):
        log = tmp_path / "log"
        fake = tmp_path / "claude"
        fake.write_text(
            FAKE.format(python=sys.executable, log=str(log), reply=json.dumps(reply))
        )
        fake.chmod(0o755)
        model = ClaudeCodeModel(model_name="sonnet", command=str(fake))
        return model, lambda: json.loads(log.read_text())

    return _make


def _acts(name, arguments):
    return {
        "structured_output": {
            "text": "",
            "host_actions": [{"action": name, "arguments_json": arguments}],
        },
        "usage": {
            "input_tokens": 1,
            "cache_read_input_tokens": 9,
            "output_tokens": 2,
        },
    }


async def test_a_tool_is_asked_for_and_not_run(answering, monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "ours")
    model, seen = answering(**_acts("add", '{"a": 1, "b": 2}'))
    said = await model.bind_tools([add]).ainvoke(
        [SystemMessage("Be kind."), HumanMessage("1+2?")]
    )
    (call,) = said.tool_calls
    assert (call["name"], call["args"]) == ("add", {"a": 1, "b": 2})
    assert said.usage_metadata["input_tokens"] == 10

    child = seen()
    assert child["argv"][child["argv"].index("--tools") + 1] == ""
    assert "Be kind." in child["system"]
    assert "Add two numbers." in child["system"]
    assert "POSTGRES_PASSWORD" not in child["env"]
    # The person's own cap on replies does not apply here.
    ours = json.loads(child["argv"][child["argv"].index("--settings") + 1])
    assert int(ours["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]) > 8000


@pytest.mark.parametrize(
    ("turns", "second_acts", "asked", "text"),
    [
        (2, True, 1, "no tools"),  # a plain answer is left alone
        (4, True, 2, ""),
        (4, False, 2, "no tools"),  # it was the answer after all
    ],
)
def test_a_reply_after_a_failed_call_is_asked_again(
    monkeypatch, turns, second_acts, asked, text
):
    _sessions.clear()
    usage = {"input_tokens": 1, "output_tokens": 2}
    gave_up = {
        "structured_output": {"text": "no tools", "host_actions": []},
        "num_turns": turns,
        "session_id": "s1",
        "total_cost_usd": 0.5,
        "usage": usage,
    }
    acts = _acts("add", "{}")["structured_output"]
    done = {"text": "same", "host_actions": []}
    second = {
        **gave_up,
        "structured_output": acts if second_acts else done,
        "total_cost_usd": 0.75,
    }
    replies, calls = [gave_up, second], []

    def run(self, system, transcript, acting, session=""):
        calls.append(session)
        return replies[len(calls) - 1]

    monkeypatch.setattr(ClaudeCodeModel, "_run", run)
    said = ClaudeCodeModel(model_name="sonnet").bind_tools([add]).invoke("1+2?")
    assert calls == ["", "s1"][:asked]
    assert said.content == text
    assert len(said.tool_calls) == (asked == 2 and second_acts)
    assert said.usage_metadata["output_tokens"] == 2 * asked
    assert said.response_metadata["cost_usd"] == (0.75 if asked == 2 else 0.5)


def test_what_happened_so_far_is_told_in_order(answering):
    model, seen = answering(result="3")
    call = {"name": "add", "args": {"a": 1}, "id": "c"}
    said = model.invoke(
        [
            HumanMessage("sum"),
            AIMessage("", tool_calls=[call]),
            ToolMessage([{"type": "text", "text": "3"}], tool_call_id="c", name="add"),
        ]
    )
    assert said.content == "3"
    told = seen()["stdin"]
    assert told.index("sum") < told.index('add {"a": 1}') < told.index("RESULT of add")


def test_the_next_step_resumes_and_sends_only_what_is_new(answering):
    model, seen = answering(result="one", session_id="s1", total_cost_usd=0.5)
    start = [SystemMessage("Be kind."), HumanMessage("first")]
    said = model.invoke(start)
    # The privacy rules may rewrite our reply before it comes back.
    redacted = said.model_copy(update={"content": "***REDACTED***"})
    then = [*start, redacted, HumanMessage("second")]

    model, seen = answering(result="two", session_id="s1", total_cost_usd=0.75)
    again = model.invoke(then)
    child = seen()
    assert child["argv"][child["argv"].index("--resume") + 1] == "s1"
    assert child["stdin"] == "USER:\nsecond"
    assert again.response_metadata["cost_usd"] == 0.25

    # Asked again from the same point, the session has moved on.
    model.invoke(then)
    assert "--resume" not in seen()["argv"]
    assert "first" in seen()["stdin"]


@pytest.mark.parametrize(
    "changed",
    [
        lambda m: [SystemMessage("Be curt."), *m[1:]],
        lambda m: [m[0], HumanMessage("edited"), *m[2:]],
    ],
)
def test_a_changed_past_starts_a_new_session(answering, changed):
    model, seen = answering(result="one", session_id="s1")
    start = [SystemMessage("Be kind."), HumanMessage("first")]
    said = model.invoke(start)
    model.invoke(changed([*start, said, HumanMessage("second")]))
    assert "--resume" not in seen()["argv"]


def test_a_session_the_cli_deleted_is_sent_whole(answering, tmp_path):
    model, _ = answering(result="one", session_id="s1")
    said = model.invoke([HumanMessage("first")])
    fake = tmp_path / "claude"
    fake.write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        "if '--resume' in sys.argv: sys.exit('No conversation found: s1')\n"
        "print(json.dumps({'result': sys.stdin.read()}))"
    )
    heard = model.invoke([HumanMessage("first"), said, HumanMessage("second")])
    assert "first" in heard.content


@pytest.mark.parametrize(
    ("reply", "says"),
    [
        ({"is_error": True, "result": "not signed in"}, "not signed in"),
        ({"result": "just prose"}, "shape"),
        (_acts("add", "{not json"), "unreadable"),
    ],
)
def test_a_bad_reply_is_an_error(answering, reply, says):
    model, _ = answering(**reply)
    with pytest.raises(LLMError, match=says):
        model.bind_tools([add]).invoke("x")


def test_production_refuses_a_personal_sign_in(monkeypatch):
    spec = parse_model_config("claude-code:sonnet")
    assert isinstance(create_model_from_spec(spec), ClaudeCodeModel)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(LLMError, match="production"):
        create_model_from_spec(spec)
