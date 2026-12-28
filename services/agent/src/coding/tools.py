"""Claude Code, Codex and the like, as something the model can call.

The other agent works with its own tools. The harness approves and
audits the hand-over as one act; what happens inside is governed by the
other agent's own permission settings, and by the one folder it is given.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import signal
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent.src.agent.claude_code_model import child_environment
from agent.src.settings import settings
from agent.utils.pylogger import get_python_logger

logger = get_python_logger()

CODING_TOOL = "run_coding_agent"

_MAX_CHARS = 20_000


class _Task(BaseModel):
    agent: str = Field(description="Which coding agent to use, by name.")
    folder: str = Field(
        description="The project folder to work in, relative to the projects folder."
    )
    task: str = Field(
        description=(
            "What to do, in full. The coding agent cannot see this "
            "conversation, so say what done looks like and how to check it."
        )
    )


def _installed() -> list[str]:
    """The agents whose command is on this machine, in the order set."""
    return [
        name
        for name, command in settings.CODING_AGENTS.items()
        if shutil.which(shlex.split(command)[0])
    ]


def _folder(root: Path, asked: str) -> Path | None:
    """The folder asked for, if it exists and is inside `root`."""
    found = (root / asked).resolve()
    return found if found.is_dir() and found.is_relative_to(root) else None


async def _run(
    argv: list[str],
    folder: Path,
    said: str,
    limit: float,
    env: Sequence[str] = (),
) -> tuple[int, str]:
    """Run to the end, or stop it and everything it started."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=folder,
        env=child_environment(env),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(said.encode()), limit)
    finally:
        # Also on cancel: a stopped run must not leave an agent editing.
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
    return process.returncode or 0, out.decode(errors="replace").strip()


async def _hand_over(agent: str, folder: str, task: str) -> str:
    """Give the task to the agent and report what it said and changed."""
    root = Path(settings.CODING_AGENT_DIR or "").expanduser().resolve()
    command = settings.CODING_AGENTS.get(agent)
    if command is None:
        return f"No coding agent '{agent}'. Have: {', '.join(_installed())}."
    where = _folder(root, folder)
    if where is None:
        return f"No folder '{folder}' in the projects folder."

    # "Task: " so that a task starting with "-" is never read as an option.
    argv = [part.replace("{task}", f"Task: {task}") for part in shlex.split(command)]
    try:
        code, said = await _run(
            argv,
            where,
            "" if "{task}" in command else task,
            settings.CODING_AGENT_TIMEOUT_SECONDS,
            settings.CODING_AGENT_ENV.get(agent, ()),
        )
    except FileNotFoundError:
        return f"'{agent}' is not installed on this machine."
    except TimeoutError:
        said = f"Stopped after {settings.CODING_AGENT_TIMEOUT_SECONDS}s, unfinished."
        code = 1
    logger.info("Coding agent '%s' finished in %s with %d", agent, where, code)

    changed = "This folder is not a git repository, so changes are not listed."
    try:
        status, listed = await _run(["git", "status", "--short", "."], where, "", 30)
        if status == 0:
            changed = f"Uncommitted changes there now:\n{listed or '(none)'}"
    except (FileNotFoundError, TimeoutError):
        pass
    ending = "finished" if code == 0 else f"failed (exit {code})"
    return f"{agent} {ending}.\n\n{said[-_MAX_CHARS:]}\n\n{changed}"


def build_coding_tools() -> list[Any]:
    """The tool, or none without a projects folder and an installed agent."""
    installed = _installed() if settings.CODING_AGENT_DIR else []
    if not installed:
        return []
    return [
        StructuredTool.from_function(
            coroutine=_hand_over,
            name=CODING_TOOL,
            description=(
                "Hand a whole coding task to another coding agent, which reads "
                "and edits files in the folder with its own tools and reports "
                f"back. Available: {', '.join(installed)}. If the person "
                f"names none, use {installed[0]}. Takes minutes. Its report is a "
                "claim, so check it before passing it on. Needs approval."
            ),
            args_schema=_Task,
        )
    ]
