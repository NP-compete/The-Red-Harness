"""Handing a task to another coding agent, with a stand-in for it."""

import asyncio
import subprocess
import sys
import time

import pytest
from agent.src.coding.tools import build_coding_tools
from agent.src.settings import settings

FAKE = """
import os, sys
task = sys.stdin.read()
open("made.txt", "w").write(task)
print("did:", task, "secret" if "POSTGRES_PASSWORD" in os.environ else "clean")
"""


@pytest.fixture
def tool(tmp_path, monkeypatch):
    (tmp_path / "fake.py").write_text(FAKE)
    (tmp_path / "slow.py").write_text("import time; time.sleep(60)")
    project = tmp_path / "projects" / "app"
    project.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    monkeypatch.setenv("POSTGRES_PASSWORD", "ours")
    monkeypatch.setattr(settings, "CODING_AGENT_DIR", str(tmp_path / "projects"))
    monkeypatch.setattr(
        settings,
        "CODING_AGENTS",
        {
            "fake": f"{sys.executable} {tmp_path / 'fake.py'}",
            "slow": f"{sys.executable} {tmp_path / 'slow.py'}",
            "absent": "no-such-agent-here",
        },
    )
    (only,) = build_coding_tools()
    return only


def _ask(agent="fake", folder="app"):
    return {"agent": agent, "folder": folder, "task": "add a page"}


def test_there_is_no_tool_until_a_folder_is_named(monkeypatch):
    monkeypatch.setattr(settings, "CODING_AGENT_DIR", None)
    assert build_coding_tools() == []


async def test_the_task_is_done_there_and_the_changes_are_listed(tool):
    said = await tool.ainvoke(_ask())
    assert "fake finished" in said
    assert "did: add a page clean" in said
    assert "?? made.txt" in said


@pytest.mark.parametrize("folder", ["..", "../..", "/", "missing"])
async def test_it_cannot_be_sent_outside_the_projects_folder(tool, folder):
    assert "No folder" in await tool.ainvoke(_ask(folder=folder))


async def test_an_unknown_or_missing_agent_says_so(tool):
    assert "No coding agent" in await tool.ainvoke(_ask(agent="x"))
    assert "not installed" in await tool.ainvoke(_ask(agent="absent"))


async def test_a_slow_agent_is_stopped(tool, monkeypatch):
    monkeypatch.setattr(settings, "CODING_AGENT_TIMEOUT_SECONDS", 1)
    assert "Stopped after 1s" in await tool.ainvoke(_ask(agent="slow"))


async def test_cancelling_the_run_stops_the_agent(tool):
    started = time.monotonic()
    running = asyncio.create_task(tool.ainvoke(_ask(agent="slow")))
    await asyncio.sleep(0.5)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert time.monotonic() - started < 10
