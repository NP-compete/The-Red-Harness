"""MCP servers beyond the ones behind a sign-in: commands, fixed headers, none."""

import json
import sys

import pytest
from agent.aegra import mcp as mcp_mod
from agent.aegra import mcp_health
from agent.src.agent.config.loader import AgentConfig
from agent.src.settings import settings

SERVER = """
from mcp.server.fastmcp import FastMCP
app = FastMCP("adder")
@app.tool()
def add(a: int, b: int) -> int:
    return a + b
app.run()
"""


def _load(tmp_path, servers):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"mcpServers": servers}))
    config = AgentConfig.__new__(AgentConfig)
    config._resolve = lambda *_: path
    return config._load_mcp_servers()


@pytest.fixture
def allowed(monkeypatch):
    monkeypatch.setattr(settings, "MCP_STDIO_ENABLED", True)


def test_a_command_is_refused_until_the_deployment_allows_it(tmp_path):
    loaded = _load(tmp_path, {"local": {"command": "npx", "args": ["x"]}})
    assert loaded["local"]["enabled"] is False


async def test_a_command_server_runs_and_answers(tmp_path, allowed, monkeypatch):
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    loaded = _load(
        tmp_path, {"adder": {"command": sys.executable, "args": [str(script)]}}
    )
    monkeypatch.setattr(mcp_mod, "_get_server_configs", lambda: loaded)

    tools = await mcp_mod.get_mcp_tools()

    # Its own tool, and no "connect me" placeholder beside it.
    assert [tool.name for tool in tools] == ["add"]
    assert "5" in str(await tools[0].ainvoke({"a": 2, "b": 3}))


def test_a_server_with_no_auth_is_not_sent_to_sign_in(tmp_path):
    loaded = _load(tmp_path, {"open": {"url": "https://x.test/mcp", "auth": False}})
    assert loaded["open"]["auth_mode"] == "none"


def test_a_server_behind_a_sign_in_still_is(tmp_path):
    loaded = _load(tmp_path, {"shut": {"url": "https://x.test/mcp"}})
    assert (loaded["shut"]["auth"], loaded["shut"]["auth_mode"]) == (True, "dcr")


def test_fixed_headers_are_sent_with_their_secrets_read(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_HEADER_KEY", "s3cret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-yours")
    monkeypatch.delenv("MCP_HEADER_GONE", raising=False)
    headers = {
        "X-Api-Key": "${MCP_HEADER_KEY}",
        "X-Team": "a",
        "X-Gone": "${MCP_HEADER_GONE}",
        "X-Stolen": "${ANTHROPIC_API_KEY}",
        "X-Vault": "${vault:some/path}",
    }
    loaded = _load(tmp_path, {"h": {"url": "https://x.test/mcp", "headers": headers}})
    built = mcp_mod._build_server_config(loaded["h"], None)
    assert built["headers"]["X-Api-Key"] == "s3cret"
    assert built["headers"]["X-Team"] == "a"
    assert not {"X-Gone", "X-Stolen", "X-Vault"} & built["headers"].keys()


async def test_health_reports_a_missing_command(monkeypatch):
    found = await mcp_health._find_mcp_command("x", "no-such-command-here")
    assert found["status"] == "unreachable"
