"""The Grafana MCP server's limits for the agents (issue #384, docs/MCP.md).

No network and no server: the tests read the files. ``grafana/mcp-tools.json`` lists
every tool of the pinned server version (written by ``scripts/grafana_mcp_tools.py``),
and the tests compare it with what agents may call:

* ``scripts/grafana-mcp.sh`` pins that version, starts the server read-only with the
  four tool groups only, and drops the environment settings that would undo that;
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


def _script_commands() -> list[str]:
    """The start script's lines without comments and blank lines, each stripped."""
    lines = START_SCRIPT.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def test_mcp_json_starts_grafana_through_the_script_without_a_token() -> None:
    servers = _json(".mcp.json")["mcpServers"]
    assert servers["grafana"] == {
        "type": "stdio",
        "command": "bash",
        "args": ["scripts/grafana-mcp.sh"],
    }


def test_the_three_servers_from_before_are_unchanged() -> None:
    servers = _json(".mcp.json")["mcpServers"]
    assert set(servers) == {"supabase", "render", "playwright", "grafana"}
    # Supabase stays pinned to staging, read-only, with its three tool groups.
    assert servers["supabase"] == {
        "type": "http",
        "url": (
            "https://mcp.supabase.com/mcp?project_ref=${SUPABASE_STAGING_PROJECT_REF:-not-set}"
            "&read_only=true&features=database,debugging,docs"
        ),
    }
    assert servers["render"] == {"type": "http", "url": "https://mcp.render.com/mcp"}
    assert servers["playwright"] == {
        "type": "stdio",
        "command": "bash",
        "args": ["scripts/playwright-mcp.sh"],
    }


def test_start_script_is_read_only_with_four_tool_groups() -> None:
    commands = _script_commands()
    # The whole option list, exactly: a second --enabled-tools or `--disable-write=false`
    # would widen the server and must fail here.
    first, last = commands.index("args=("), commands.index(")")
    assert commands[first + 1 : last] == [
        '--enabled-tools "search,datasource,dashboard,folder"',
        "--disable-write",
        "--usage-stats disabled",
    ]
    # The lines after the list are compared one by one in the next test.
    script = "\n".join(commands)
    # Options that would bring write or query tools back, or choose tools from a file.
    for option in ("--enable-write-tools", "--enable-query", "--config", "-config"):
        assert option not in script, option


def test_start_script_drops_the_settings_that_would_undo_its_limits() -> None:
    # The server reads settings from the environment too (GRAFANA_MCP_CONFIG can add a write
    # tool back in spite of --disable-write), and a session's environment holds secrets. So
    # only the names listed here pass; adding one is a decision (docs/MCP.md).
    # Every line after the option list is compared, so nothing can be slipped in between
    # the filter and the start (an `export GRAFANA_MCP_CONFIG=...`, for example).
    commands = _script_commands()
    assert commands[commands.index(")") + 1 :] == [
        "keep=(",
        "PATH HOME USER LANG LC_ALL TMPDIR TMP TEMP",
        "HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy "
        "SSL_CERT_FILE SSL_CERT_DIR",
        "XDG_CACHE_HOME XDG_DATA_HOME UV_CACHE_DIR UV_PYTHON_INSTALL_DIR "
        "UV_NATIVE_TLS UV_SYSTEM_CERTS",
        "SYSTEMROOT USERPROFILE APPDATA LOCALAPPDATA",
        "GRAFANA_URL GRAFANA_SERVICE_ACCOUNT_TOKEN GRAFANA_SERVICE_ACCOUNT_TOKEN_FILE",
        ")",
        "for name in $(compgen -e); do",
        '[[ " ${keep[*]} " == *" $name "* ]] || export -n "$name"',
        "done",
        'exec uvx --quiet "mcp-grafana==${GRAFANA_MCP_VERSION}" "${args[@]}"',
    ]
    # And the lines before it: nothing but the pin, the address and the option list.
    assert commands[: commands.index("args=(")] == [
        "set -euo pipefail",
        f'GRAFANA_MCP_VERSION="{_snapshot()["version"]}"',
        'export GRAFANA_URL="https://tinymonorail3193.grafana.net"',
    ]


def test_tool_list_is_of_the_pinned_version() -> None:
    commands = _script_commands()
    pinned = [
        re.fullmatch(r'GRAFANA_MCP_VERSION="([0-9]+\.[0-9]+\.[0-9]+)"', line) for line in commands
    ]
    versions = [match.group(1) for match in pinned if match]
    assert len(versions) == 1, "the server version must be pinned once, to an exact release"
    assert sum("GRAFANA_MCP_VERSION=" in line for line in commands) == 1
    assert _snapshot()["version"] == versions[0], (
        "the version changed: run `uv run python scripts/grafana_mcp_tools.py` to list its tools"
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
