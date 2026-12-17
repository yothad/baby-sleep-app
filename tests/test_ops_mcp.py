"""The read-only MCP bridge (``ops_mcp.py``) that cloud runs use for Render and Supabase.

No network: a fake MCP server (``httpx.MockTransport``) answers. The tests check the
allowlist, the URLs (staging only, read-only), the session handshake and both answer
formats (JSON and server-sent events).
"""

import json
from typing import Any

import httpx
import pytest

from baby_sleep.ops_mcp import (
    PLACEHOLDER_AUTH,
    READ_ONLY_TOOLS,
    McpBridge,
    McpError,
    server_url,
)


class FakeServer:
    """A tiny MCP server: records every request, answers like Render's or Supabase's."""

    def __init__(self, sse: bool = False, status: int = 200, tool_error: bool = False) -> None:
        self.sse = sse
        self.status = status
        self.tool_error = tool_error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status)
        body = json.loads(request.content)
        method = body["method"]
        if method.startswith("notifications/"):
            return httpx.Response(202)
        result: dict[str, Any] = {}
        if method == "tools/list":
            result = {
                "tools": [
                    {"name": "list_deploys", "description": "Deploys\nmore", "inputSchema": {}},
                    {"name": "trigger_deploy", "description": "Deploy now"},
                ]
            }
        elif method == "tools/call":
            text = f"called {body['params']['name']} with {json.dumps(body['params']['arguments'])}"
            result = {"content": [{"type": "text", "text": text}], "isError": self.tool_error}
        answer = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        headers = {"mcp-session-id": "sess-1"}
        if self.sse:
            headers["content-type"] = "text/event-stream"
            return httpx.Response(200, headers=headers, text=f"event: message\ndata: {answer}\n\n")
        headers["content-type"] = "application/json"
        return httpx.Response(200, headers=headers, text=answer)


def _bridge(server: FakeServer, name: str = "render") -> McpBridge:
    return McpBridge(name, client=httpx.Client(transport=httpx.MockTransport(server)))


def test_call_does_the_handshake_and_returns_the_text() -> None:
    fake = FakeServer()
    out = _bridge(fake).call("list_deploys", {"serviceId": "srv-x", "limit": 1})
    assert out == 'called list_deploys with {"serviceId": "srv-x", "limit": 1}'
    methods = [json.loads(r.content)["method"] for r in fake.requests]
    assert methods == ["initialize", "notifications/initialized", "tools/call"]
    # The key is added by the environment's proxy, never by this code.
    assert all(r.headers["authorization"] == PLACEHOLDER_AUTH for r in fake.requests)
    assert fake.requests[-1].headers["mcp-session-id"] == "sess-1"


def test_server_sent_event_answers_are_read() -> None:
    assert _bridge(FakeServer(sse=True)).call("list_deploys", {}).startswith("called")


@pytest.mark.parametrize(
    "server,tool",
    [
        ("render", "trigger_deploy"),
        ("render", "list_environment_variables"),
        ("render", "update_environment_variables"),
        ("render", "suspend_service"),
        ("render", "submit_feedback"),
        ("supabase", "apply_migration"),
    ],
)
def test_tools_off_the_read_only_list_are_refused_before_any_request(
    server: str, tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPABASE_STAGING_PROJECT_REF", "abc123")
    fake = FakeServer()
    with pytest.raises(McpError, match="not on the read-only list"):
        _bridge(fake, server).call(tool, {})
    assert fake.requests == []


def test_list_tools_shows_only_allowed_tools() -> None:
    tools = _bridge(FakeServer()).list_tools()
    assert [t.name for t in tools] == ["list_deploys"]


def test_a_missing_key_says_what_to_set_up() -> None:
    with pytest.raises(McpError, match="401: no key"):
        _bridge(FakeServer(status=401)).call("list_deploys", {})


def test_a_tool_error_is_raised() -> None:
    with pytest.raises(McpError, match="failed: called"):
        _bridge(FakeServer(tool_error=True)).call("list_deploys", {})


def test_supabase_url_is_staging_and_read_only() -> None:
    url = server_url("supabase", {"SUPABASE_STAGING_PROJECT_REF": "abc123"})
    assert "project_ref=abc123" in url
    assert "read_only=true" in url


@pytest.mark.parametrize("ref", ["", "abc&read_only=false"])
def test_supabase_needs_a_plain_project_ref(ref: str) -> None:
    with pytest.raises(McpError, match="SUPABASE_STAGING_PROJECT_REF"):
        server_url("supabase", {"SUPABASE_STAGING_PROJECT_REF": ref})


def test_unknown_server_is_refused() -> None:
    with pytest.raises(McpError, match="unknown server"):
        server_url("airtable", {})


def test_no_write_tool_is_on_the_list() -> None:
    words = ("create", "update", "delete", "trigger", "suspend", "resume", "apply", "deploy_")
    for server, tools in READ_ONLY_TOOLS.items():
        for tool in tools:
            assert not tool.startswith(words), f"{server}.{tool}"
        assert "list_environment_variables" not in tools


def test_cli_refuses_a_write_tool_and_bad_json(run_cli) -> None:  # type: ignore[no-untyped-def]
    r = run_cli("mcp-call", "render", "trigger_deploy", "{}")
    assert r.exit_code == 1
    assert "not on the read-only list" in r.output
    r = run_cli("mcp-call", "render", "list_deploys", "[1]")
    assert r.exit_code == 1
    assert "JSON object" in r.output
