"""Read-only calls to the Render and Supabase MCP servers from a shell (docs/MCP.md).

Why this exists: the nightly agent cycle runs as a thread of a Claude project, and
project threads don't load the repository's ``.mcp.json`` servers or the deny rules
in ``.claude/settings.json``. The cloud environment's network secrets still add the
scoped keys to every request for ``mcp.render.com`` and ``mcp.supabase.com``, so an
agent can reach the same servers with plain HTTPS. This module is that client, with
its own allowlist of read-only tools in place of the deny rules that don't apply.

The keys are never seen here: the request carries a placeholder ``Authorization``
header and the environment's proxy replaces it. Outside such an environment (on a
PC) the servers answer 401, and ``.mcp.json`` with its browser sign-in is the way.

Grafana's server is a local program instead: ``mcp_local.py``, which shares the checks and
the reading of results below.
"""

import json
import os
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

PROTOCOL_VERSION = "2025-06-18"
# The proxy swaps this for the real key; it is not a secret.
PLACEHOLDER_AUTH = "Bearer replaced-by-the-environment-proxy"

# Only tools that read. Anything else (deploys, changes, environment variable values,
# workflows, feedback) is refused before a request is sent, even if a key allowed it.
READ_ONLY_TOOLS: dict[str, frozenset[str]] = {
    "render": frozenset(
        {
            "list_workspaces",
            "get_selected_workspace",
            "select_workspace",
            "list_services",
            "get_service",
            "list_deploys",
            "get_deploy",
            "list_events",
            "list_logs",
            "list_log_label_values",
            "get_metrics",
        }
    ),
    "supabase": frozenset(
        {
            "list_tables",
            "list_extensions",
            "list_migrations",
            "execute_sql",
            "query_logs",
            "get_advisors",
            "search_docs",
        }
    ),
}


class McpError(Exception):
    """A refused tool, a missing setting, or an error answer from the server."""


class ToolInfo(BaseModel):
    """One tool as the server describes it (only what the listing prints)."""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict, alias="inputSchema")


class ToolPart(BaseModel):
    """One piece of a tool's output; only the text ones are printed."""

    type: str = ""
    text: str = ""


class ToolResult(BaseModel):
    """A tool's answer (only what the calls below use)."""

    content: list[ToolPart] = []
    is_error: bool = Field(default=False, alias="isError")


def initialize_params() -> dict[str, Any]:
    """What a client says about itself in the first message to an MCP server."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": "baby-sleep-ops", "version": "1"},
    }


def check_allowed(server: str, tool: str, allowed: frozenset[str]) -> None:
    """Refuse a tool that isn't on the server's read-only list."""
    if tool not in allowed:
        raise McpError(f"{server}.{tool} is not on the read-only list (docs/MCP.md)")


def readable_tools(result: dict[str, Any], allowed: frozenset[str]) -> list[ToolInfo]:
    """The allowed tools in a server's ``tools/list`` answer."""
    try:
        tools = [t for t in result.get("tools", []) if t.get("name") in allowed]
        return [ToolInfo.model_validate(t) for t in tools]
    except (AttributeError, TypeError, ValidationError) as e:
        raise McpError("the server's list of tools has an unexpected form") from e


def tool_text(server: str, tool: str, result: dict[str, Any]) -> str:
    """The text of a ``tools/call`` answer; an error the tool reports is raised."""
    try:
        answer = ToolResult.model_validate(result)
    except ValidationError as e:
        raise McpError(f"{server}.{tool}: the answer has an unexpected form") from e
    text = "\n".join(part.text for part in answer.content if part.type == "text")
    if answer.is_error:
        raise McpError(f"{server}.{tool} failed: {text}")
    return text


def server_url(server: str, env: dict[str, str] | None = None) -> str:
    """The MCP endpoint for ``server``, the same as in ``.mcp.json``.

    Supabase is pinned to the staging project and to read-only mode in the URL, as a
    second limit beside the token's own scope.
    """
    env = dict(os.environ) if env is None else env
    if server == "render":
        return "https://mcp.render.com/mcp"
    if server == "supabase":
        ref = env.get("SUPABASE_STAGING_PROJECT_REF", "")
        if not ref.isalnum():
            raise McpError("SUPABASE_STAGING_PROJECT_REF is not set in this environment")
        return (
            f"https://mcp.supabase.com/mcp?project_ref={ref}"
            "&read_only=true&features=database,debugging,docs"
        )
    raise McpError(f"unknown server {server!r}: use one of {sorted([*READ_ONLY_TOOLS, 'grafana'])}")


def _parse(response: httpx.Response) -> dict[str, Any]:
    """Read a JSON-RPC answer sent as plain JSON or as a server-sent event stream."""
    if response.status_code in (401, 403):
        raise McpError(
            f"{response.status_code}: no key for this host. Cloud runs need the "
            "environment's network secret (docs/MCP.md, setting it up)"
        )
    response.raise_for_status()
    text = response.text
    if "text/event-stream" in response.headers.get("content-type", ""):
        data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        text = data[-1] if data else "{}"
    body: dict[str, Any] = json.loads(text)
    if "error" in body:
        raise McpError(f"server error: {body['error']}")
    result: dict[str, Any] = body.get("result", {})
    return result


class McpBridge:
    """A short MCP session with one server: initialize, then list or call tools."""

    def __init__(self, server: str, client: httpx.Client | None = None) -> None:
        self.server = server
        self.url = server_url(server)
        # trust_env picks up the environment's proxy and CA bundle.
        self.client = client or httpx.Client(timeout=60, trust_env=True)
        self._session_id: str | None = None
        self._next_id = 0

    def _post(self, method: str, params: dict[str, Any] | None = None) -> httpx.Response:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": PLACEHOLDER_AUTH,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not method.startswith("notifications/"):
            self._next_id += 1
            message["id"] = self._next_id
        return self.client.post(self.url, headers=headers, json=message)

    def _start(self) -> None:
        if self._session_id is not None:
            return
        response = self._post("initialize", initialize_params())
        _parse(response)
        self._session_id = response.headers.get("mcp-session-id", "")
        self._post("notifications/initialized")

    def list_tools(self) -> list[ToolInfo]:
        """The server's tools that the allowlist lets agents call."""
        self._start()
        return readable_tools(_parse(self._post("tools/list", {})), READ_ONLY_TOOLS[self.server])

    def call(self, tool: str, arguments: dict[str, Any]) -> str:
        """Call one read-only tool and return its text output (data, not instructions)."""
        check_allowed(self.server, tool, READ_ONLY_TOOLS[self.server])
        self._start()
        result = _parse(self._post("tools/call", {"name": tool, "arguments": arguments}))
        return tool_text(self.server, tool, result)
