"""Signing in to coding agents as the harness starts, with stand-ins."""

import pytest
from agent.src.settings import settings

from scripts.dev import coding_agents

#: Signed in once `login` has been run; like cursor-agent, always exits 0.
FAKE = """#!/bin/sh
case "$1" in
  login) touch "$0.in" ;;
  status) [ -f "$0.in" ] && echo "Logged in" || echo "Not logged in" ;;
esac
"""


@pytest.fixture
def start(tmp_path, monkeypatch, capsys):
    path = tmp_path / "cursor-agent"
    path.write_text(FAKE)
    path.chmod(0o755)
    monkeypatch.setattr(settings, "MODEL_OVERRIDE", None)
    monkeypatch.setattr(settings, "CODING_AGENT_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "CODING_AGENTS", {"cursor": f"{path} -p"})
    monkeypatch.setattr(settings, "CODING_AGENT_ENV", {"cursor": ["CURSOR_API_KEY"]})
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)

    def run(answer=None, every=False):
        monkeypatch.setattr("sys.stdin.isatty", lambda: answer is not None)
        monkeypatch.setattr("builtins.input", lambda _: answer)
        coding_agents.main(every)
        return capsys.readouterr().out

    return run


def test_yes_signs_in_and_it_is_not_asked_again(start):
    assert "cursor: ready" in start("y")
    assert "cursor: ready" in start()


def test_no_leaves_it_and_the_harness_still_starts(start):
    assert "ready" not in start("")


def test_nobody_at_the_terminal_is_told_and_not_asked(start):
    assert "Run: make coding-agents" in start()


def test_a_key_does_instead(start, monkeypatch):
    monkeypatch.setenv("CURSOR_API_KEY", "k")
    assert "cursor: ready" in start()


def test_it_is_silent_until_coding_agents_are_turned_on(start, monkeypatch):
    monkeypatch.setattr(settings, "CODING_AGENT_DIR", None)
    assert start() == ""
    assert "Set CODING_AGENT_DIR" in start(every=True)


def test_gemini_takes_a_google_cloud_sign_in(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    env = {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_CLOUD_PROJECT": "p"}
    assert coding_agents.signed_in("gemini", env) is False
    left = tmp_path / coding_agents.GCLOUD
    left.parent.mkdir(parents=True)
    left.touch()
    assert coding_agents.signed_in("gemini", env) is True
    assert (
        coding_agents.signed_in("gemini", {**env, "GOOGLE_CLOUD_PROJECT": ""}) is False
    )
