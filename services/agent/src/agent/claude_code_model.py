"""Claude Code as the model behind the agent, on one person's own machine.

`claude -p` answers each step with either text or the tools it wants.
It is given no tools of its own: the harness still runs every tool, so
approvals, policy and audit apply exactly as for any other model.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import uuid
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent.src.exceptions import LLMError

#: What the child may see of our environment. The rest holds this
#: deployment's own secrets.
_PASSED_ON = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_*", "TMPDIR")
_CLAUDE_CODE = ("ANTHROPIC_*", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")

#: Not called "tools": the CLI's model then tries to call them itself.
_REPLY = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "host_actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "arguments_json": {"type": "string"},
                },
                "required": ["action", "arguments_json"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["text", "host_actions"],
    "additionalProperties": False,
}

_HOW_TO_ACT = """

# How you act here

You are the reasoning step of a host program. You cannot run anything
yourself. Wherever the instructions above speak of calling a tool, do it
by listing the action in `host_actions` in your reply: the host runs it
and shows you the result as the next RESULT. Never try to call one of
these names directly, and never say one is unavailable.

`arguments_json` is a JSON object, as a string, matching the action's
parameters. Put nothing in `host_actions` when you are giving your final
answer in `text`.{must}

The actions the host can run:
{actions}"""


class ClaudeCodeModel(BaseChatModel):
    """A chat model that asks the `claude` command for each reply."""

    model_name: str
    command: str = "claude"
    timeout_seconds: int = 600

    @property
    def _llm_type(self) -> str:
        return "claude-code"

    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: Any = None,
        **kwargs: Any,
    ) -> Runnable[Any, AIMessage]:
        """Offer these tools on every call."""
        described = [convert_to_openai_tool(tool)["function"] for tool in tools]
        must = tool_choice not in (None, False, "auto", "none")
        return self.bind(actions=described, must_act=must, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        *,
        actions: list[dict[str, Any]] | None = None,
        must_act: bool = False,
        **kwargs: Any,
    ) -> ChatResult:
        # shortcut: the whole conversation is sent as text each step and
        # nothing streams; keep a `--resume` session if cost matters.
        system = "\n\n".join(_text(m) for m in messages if isinstance(m, SystemMessage))
        if actions:
            system += _HOW_TO_ACT.format(
                must=" You must list at least one this time." if must_act else "",
                actions="\n".join(json.dumps(action) for action in actions),
            )
        reply = self._run(system, _transcript(messages), bool(actions))
        return ChatResult(generations=[ChatGeneration(message=_message(reply))])

    def _run(self, system: str, transcript: str, acting: bool) -> dict[str, Any]:
        """One `claude -p`, in an empty directory, and its JSON reply."""
        argv = [self.command, "-p", "--safe-mode", "--strict-mcp-config"]
        argv += ["--no-session-persistence", "--tools", ""]
        argv += ["--model", self.model_name, "--output-format", "json"]
        if acting:
            argv += ["--json-schema", json.dumps(_REPLY)]
        with tempfile.TemporaryDirectory() as empty:
            # A file, because one argument has a length limit on Linux.
            prompt = Path(empty) / "system.txt"
            prompt.write_text(system or "You are a helpful assistant.")
            argv += ["--system-prompt-file", str(prompt)]
            try:
                ran = subprocess.run(  # noqa: S603 - fixed argv, no shell
                    argv,
                    input=transcript,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    cwd=empty,
                    env=child_environment(_CLAUDE_CODE),
                )
            except FileNotFoundError as missing:
                raise LLMError(f"'{self.command}' is not installed") from missing
            except subprocess.TimeoutExpired as late:
                raise LLMError(
                    f"Claude Code gave no answer in {self.timeout_seconds}s"
                ) from late
        try:
            reply: dict[str, Any] = json.loads(ran.stdout)
        except ValueError as broke:
            said = (ran.stderr or ran.stdout).strip()[-300:]
            raise LLMError(f"Claude Code exited {ran.returncode}: {said}") from broke
        if reply.get("is_error"):
            raise LLMError(f"Claude Code: {str(reply.get('result'))[:300]}")
        if acting and not isinstance(reply.get("structured_output"), dict):
            raise LLMError("Claude Code replied without the shape it was asked for")
        return reply


def child_environment(also: Sequence[str] = ()) -> dict[str, str]:
    """The part of our environment a child needs, plus names matching `also`."""
    return {
        name: value
        for name, value in os.environ.items()
        if any(fnmatchcase(name, wanted) for wanted in (*_PASSED_ON, *also))
    }


def _text(message: BaseMessage) -> str:
    """A message's text, saying where something else was left out."""
    if isinstance(message.content, str):
        return message.content
    return "\n".join(
        part
        if isinstance(part, str)
        else str(part.get("text") or f"[{part.get('type', 'content')} not shown]")
        for part in message.content
    )


def _transcript(messages: list[BaseMessage]) -> str:
    """The conversation so far, one labelled turn after another."""
    turns = []
    for message in messages:
        if isinstance(message, SystemMessage):
            continue
        if isinstance(message, ToolMessage):
            turns.append(f"RESULT of {message.name or 'action'}:\n{_text(message)}")
        elif isinstance(message, AIMessage):
            asked = "".join(
                f"\n[asked the host for {call['name']} {json.dumps(call['args'])}]"
                for call in message.tool_calls
            )
            turns.append(f"YOU:\n{_text(message)}{asked}")
        else:
            turns.append(f"USER:\n{_text(message)}")
    return "\n\n".join(turns)


def _message(reply: dict[str, Any]) -> AIMessage:
    """The CLI's reply as the message a model would have returned."""
    said = reply.get("structured_output") or {"text": reply.get("result") or ""}
    calls = []
    for one in said.get("host_actions") or []:
        try:
            arguments = json.loads(one["arguments_json"] or "{}")
        except ValueError as broke:
            raise LLMError(
                f"Claude Code sent unreadable arguments for {one['action']}"
            ) from broke
        calls.append(
            {"name": one["action"], "args": arguments, "id": f"cc_{uuid.uuid4().hex}"}
        )
    used = reply.get("usage") or {}
    read = used.get("cache_read_input_tokens") or 0
    written = used.get("cache_creation_input_tokens") or 0
    sent = (used.get("input_tokens") or 0) + read + written
    out = used.get("output_tokens") or 0
    return AIMessage(
        content=str(said.get("text") or ""),
        tool_calls=calls,
        usage_metadata={
            "input_tokens": sent,
            "output_tokens": out,
            "total_tokens": sent + out,
            "input_token_details": {"cache_read": read, "cache_creation": written},
        },
        response_metadata={"cost_usd": reply.get("total_cost_usd")},
    )
