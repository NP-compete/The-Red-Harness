"""A second model reads the work before an answer goes out."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages.ai import add_usage

from agent.src.agent.claude_code_model import _transcript
from agent.src.security.fencing import fence
from agent.utils.pylogger import get_python_logger

logger = get_python_logger()

_FOUND = "A check of my draft answer found this:"

_ASK = """Another agent is about to give the last reply in the transcript \
below. Nobody has seen it, and nothing in it has been run or sent.

Check whether that reply, on top of what was already done, does exactly \
what was asked: the right items, nothing missed, nothing extra changed, \
and an answer in the form asked for. Rely only on the transcript. Long \
results in it are cut, and say so. Do not object to style.

If it is right, or you cannot point to a concrete mistake, reply with \
only: OK
Otherwise reply with REVISE: and then the concrete mistake and what to \
check or change, in at most five sentences.

{transcript}"""

_REVISE = """Your last reply was not sent. A reviewer raised this, and may \
be wrong:
{objection}
Check it against the data, then reply again in full. Do not mention the \
review."""


def _since_asked(messages: list[BaseMessage]) -> list[BaseMessage]:
    """What has happened since a person last wrote."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index + 1 :]
    return messages


def _shortened(message: BaseMessage, limit: int) -> BaseMessage:
    """The message with the middle of a long text taken out."""
    text = message.text
    if isinstance(message, AIMessage) or len(text) <= limit:
        return message
    half = limit // 2
    cut = f"{text[:half]}\n[... {len(text) - 2 * half} characters cut ...]\n{text[-half:]}"
    return message.model_copy(update={"content": cut})


def _objection(verdict: str) -> str:
    """What the checker found wrong, or nothing."""
    _, found, said = verdict.partition("REVISE:")
    return said.strip() if found else ""


def _unstreamed(model: Any) -> Any:
    """The same model, with its words kept back until the reply is final."""
    if not isinstance(model, BaseChatModel):
        return model
    return model.model_copy(update={"tags": [*(model.tags or []), "nostream"]})


class AnswerCheckMiddleware(AgentMiddleware):
    """Sends a draft answer to another model, and back if it finds a mistake.

    It sits inside the privacy middleware, so the checker is shown what
    the main model was shown and no more.
    """

    def __init__(
        self,
        checker: BaseChatModel,
        *,
        max_rounds: int = 2,
        only_when: str = "",
        max_result_chars: int = 4000,
    ) -> None:
        """Check with `checker`, asking for at most `max_rounds` revisions."""
        super().__init__()
        self._checker = _unstreamed(checker)
        self._max_rounds = max_rounds
        self._only_when = re.compile(only_when) if only_when else None
        self._max_result_chars = max_result_chars

    def _worth_checking(self, asked: list[BaseMessage], draft: Any) -> bool:
        """Whether this is an answer, and one the settings pick out."""
        if not isinstance(draft, AIMessage) or draft.tool_calls or not draft.text:
            return False
        if self._only_when is not None:
            return self._only_when.search(draft.text) is not None
        return any(isinstance(m, ToolMessage) for m in _since_asked(asked))

    async def _check(self, messages: list[BaseMessage]) -> AIMessage | None:
        """The checker's reply, or None when it could not be had."""
        first = next((m for m in messages if isinstance(m, HumanMessage)), messages[-1])
        # Whole: the first message is usually where the task is set out.
        shown = [
            m if m is first else _shortened(m, self._max_result_chars) for m in messages
        ]
        ask = _ASK.format(
            transcript=fence(_transcript(shown), source="the other agent's work")
        )
        try:
            reply: AIMessage = await self._checker.ainvoke([HumanMessage(content=ask)])
            return reply
        except Exception as error:
            logger.warning("Answer check failed, sending the draft: %s", error)
            return None

    async def awrap_model_call(
        self,
        request: Any,
        handler: Callable[[Any], Awaitable[Any]],
    ) -> Any:
        """Answer, have it checked, and answer again if it was wrong."""
        request = request.override(model=_unstreamed(request.model))
        messages = list(request.messages)
        response = await handler(request)
        rounds = sum(
            isinstance(m, AIMessage) and _FOUND in m.text
            for m in _since_asked(messages)
        )
        extra, objection = None, ""
        while rounds < self._max_rounds:
            draft: Any = response.result[-1] if response.result else None
            if draft is None or not self._worth_checking(request.messages, draft):
                break
            verdict = await self._check([*messages, draft])
            if verdict is None:
                break
            extra = add_usage(extra, verdict.usage_metadata)
            objection = _objection(verdict.text)
            logger.info("Answer check: %s", "revise" if objection else "ok")
            if not objection:
                break
            rounds += 1
            extra = add_usage(extra, draft.usage_metadata)
            note = HumanMessage(content=_REVISE.format(objection=objection))
            messages = [*messages, draft, note]
            response = await handler(request.override(messages=messages))

        final = response.result[-1] if response.result else None
        if isinstance(final, AIMessage):
            if extra is not None:
                # The spending limit counts what is on the reply.
                final.usage_metadata = add_usage(final.usage_metadata, extra)
            if objection and final.tool_calls:
                # The draft is not kept, so the next call needs the reason.
                final.content = f"{_FOUND} {objection}\n\n{final.text}".strip()
        return response
