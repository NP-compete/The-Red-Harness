"""Claude Code as the engine, with a stand-in for the command."""

import json
import sys

import pytest
from agent.src.agent.claude_code_model import ClaudeCodeModel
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
