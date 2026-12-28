"""Is each coding agent signed in, and if not, start its own sign-in.

`make dev` asks before the harness starts, once it may hand tasks to
coding agents or runs on Claude Code itself. `make coding-agents` asks
at any time. The harness never sees a password or a token: the agent's
own command does the sign-in and keeps the result.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services"))

from agent.src.agent.claude_code_model import child_environment  # noqa: E402
from agent.src.settings import settings  # noqa: E402

#: By command: how it says who is signed in, and how it signs in.
SIGN_IN = {
    "claude": (["auth", "status"], ["auth", "login"]),
    "codex": (["login", "status"], ["login"]),
    "cursor-agent": (["status"], ["login"]),
}

#: By command: the key that does instead of a sign-in.
KEY = {
    "claude": "ANTHROPIC_API_KEY",
    "codex": "CODEX_API_KEY",
    "cursor-agent": "CURSOR_API_KEY",
    "gemini": "GEMINI_API_KEY",
}

#: What `gcloud auth application-default login` leaves behind.
GCLOUD = ".config/gcloud/application_default_credentials.json"


def wanted(every: bool) -> dict[str, str]:
    """The agents this deployment may use, by name, that are installed."""
    commands = {
        name: shlex.split(command)[0]
        for name, command in settings.CODING_AGENTS.items()
        if every or settings.CODING_AGENT_DIR
    }
    if (settings.MODEL_OVERRIDE or "").startswith("claude-code:"):
        commands["claude-code"] = "claude"
    return {name: path for name, path in commands.items() if shutil.which(path)}


def signed_in(command: str, env: dict[str, str]) -> bool | None:
    """What the agent itself says, or None when it cannot be asked."""
    kind = Path(command).name
    if env.get(KEY.get(kind, "")):
        return True
    if kind == "gemini" and env.get("GOOGLE_GENAI_USE_VERTEXAI") == "true":
        return bool(env.get("GOOGLE_CLOUD_PROJECT")) and (Path.home() / GCLOUD).exists()
    if kind not in SIGN_IN:
        return False if kind in KEY else None
    try:
        asked = subprocess.run(
            [command, *SIGN_IN[kind][0]],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return None
    # cursor-agent exits 0 either way.
    said = (asked.stdout + asked.stderr).lower()
    return asked.returncode == 0 and "not logged in" not in said


def offer(name: str, command: str) -> None:
    """Say how this agent stands, and sign in if the person wants to."""
    env = child_environment([*settings.CODING_AGENT_ENV.get(name, ()), "TERM"])
    kind = Path(command).name
    state = signed_in(command, env)
    if state is None:
        print(f"   {name}: cannot tell whether it is signed in")
    elif state:
        print(f"   {name}: ready")
    elif kind not in SIGN_IN:
        print(
            f"   {name}: needs {KEY[kind]} or a Google Cloud sign-in, see .env.example"
        )
    elif not sys.stdin.isatty():
        print(f"   {name}: not signed in. Run: make coding-agents")
    elif input(f"   {name}: not signed in. Sign in now? [y/N] ").lower() in (
        "y",
        "yes",
    ):
        subprocess.run([command, *SIGN_IN[kind][1]], env=env)
        print(f"   {name}: {'ready' if signed_in(command, env) else 'not signed in'}")


def main(every: bool) -> None:
    """Go through the agents in turn; with `every`, unused ones too."""
    agents = wanted(every)
    if agents:
        print("── coding agents")
    for name, command in agents.items():
        offer(name, command)
    if every and not agents:
        print("No coding agent in CODING_AGENTS is installed.")
    if every and not settings.CODING_AGENT_DIR:
        print("Set CODING_AGENT_DIR in .env to let the harness hand them tasks.")


if __name__ == "__main__":
    try:
        main(every="--all" in sys.argv)
    except (EOFError, KeyboardInterrupt):
        print()
