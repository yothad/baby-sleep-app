"""The Grafana MCP server's limits for the agents (issue #384, docs/MCP.md).

No network and no server: the tests read the files. ``grafana/mcp-tools.json`` lists
every tool of the pinned server version (written by ``scripts/grafana_mcp_tools.py``),
and the tests compare it with what agents may call:

* ``scripts/grafana-mcp.sh`` pins that version and starts the server read-only, with
  the four tool groups only;
* ``.claude/settings.json`` denies every other tool, so a new write tool in a later
  version fails here until someone decides about it;
* no token is in the server's entry, the script or the list.
"""

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
START_SCRIPT = ROOT / "scripts" / "grafana-mcp.sh"
PREFIX = "mcp__grafana__"

# What an agent may call: reading dashboards, folders and the list of data sources.
# Adding a tool here is a flagged change (docs/MCP.md, "Changing things").
ALLOWED_TOOLS = frozenset(
    {
        "search_dashboards",
        "search_folders",
        "get_dashboard_summary",
        "get_dashboard_property",
        "get_dashboard_panel_queries",
        "get_dashboard_by_uid",
        "list_dashboard_versions",
        "list_datasources",
        "get_datasource",
        "check_datasources_health",
    }
)


def _json(path: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((ROOT / path).read_text(encoding="utf-8"))
    return body


def _snapshot() -> dict[str, Any]:
    return _json("grafana/mcp-tools.json")


def _denied() -> set[str]:
    deny: list[str] = _json(".claude/settings.json")["permissions"]["deny"]
    return {rule.removeprefix(PREFIX) for rule in deny if rule.startswith(PREFIX)}


def test_mcp_json_starts_grafana_through_the_script_without_a_token() -> None:
    servers = _json(".mcp.json")["mcpServers"]
    assert servers["grafana"] == {
        "type": "stdio",
        "command": "bash",
        "args": ["scripts/grafana-mcp.sh"],
    }
    # The three servers that were there before are untouched.
    assert set(servers) == {"supabase", "render", "playwright", "grafana"}


def test_start_script_is_read_only_with_four_tool_groups() -> None:
    script = START_SCRIPT.read_text(encoding="utf-8")
    assert '--enabled-tools "search,datasource,dashboard,folder"' in script
    assert "--disable-write" in script
    assert "--usage-stats disabled" in script
    # Options that would bring write or query tools back.
    assert "--enable-write-tools" not in script
    assert "--enable-query" not in script


def test_tool_list_is_of_the_pinned_version() -> None:
    script = START_SCRIPT.read_text(encoding="utf-8")
    pinned = re.search(r'^GRAFANA_MCP_VERSION="([0-9]+\.[0-9]+\.[0-9]+)"$', script, re.M)
    assert pinned is not None, "the server version must be pinned to an exact release"
    assert "mcp-grafana==${GRAFANA_MCP_VERSION}" in script
    assert _snapshot()["version"] == pinned.group(1), (
        "the version changed: run `python3 scripts/grafana_mcp_tools.py` to list its tools"
    )


def test_agents_are_offered_only_the_allowed_read_only_tools() -> None:
    snapshot = _snapshot()
    assert set(snapshot["offered"]) == ALLOWED_TOOLS
    not_read_only = {name for name in ALLOWED_TOOLS if not snapshot["tools"].get(name)}
    assert not not_read_only, f"the server doesn't mark these as read-only: {not_read_only}"


def test_every_other_tool_of_the_server_is_denied() -> None:
    every_tool = set(_snapshot()["tools"])
    must_be_denied = every_tool - ALLOWED_TOOLS
    denied = _denied()
    assert not must_be_denied - denied, (
        "add to the deny rules in .claude/settings.json: "
        f"{sorted(PREFIX + name for name in must_be_denied - denied)}"
    )
    assert not denied & ALLOWED_TOOLS
    # A rule for a tool this version doesn't have is a typo or a leftover.
    assert not denied - every_tool, f"deny rules for unknown tools: {sorted(denied - every_tool)}"


def test_every_write_tool_of_the_server_is_denied() -> None:
    write_tools = {name for name, read_only in _snapshot()["tools"].items() if not read_only}
    assert len(write_tools) > 30, "the list looks cut short"
    assert {"update_dashboard", "create_folder", "grafana_api_request"} <= write_tools
    assert write_tools <= _denied()


def test_no_token_in_the_grafana_mcp_files() -> None:
    files = (".mcp.json", "scripts/grafana-mcp.sh", "scripts/grafana_mcp_tools.py")
    for path in (*files, "grafana/mcp-tools.json"):
        text = (ROOT / path).read_text(encoding="utf-8")
        # A Grafana service account token starts with "glsa_".
        assert "glsa_" not in text, path
        assert not re.search(r"GRAFANA_(SERVICE_ACCOUNT_TOKEN|API_KEY)\s*=\s*\S", text), path
