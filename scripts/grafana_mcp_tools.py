"""Write ``grafana/mcp-tools.json``: every tool of the pinned Grafana MCP server.

Run it after changing the version or the options in ``scripts/grafana-mcp.sh``::

    uv run python scripts/grafana_mcp_tools.py

It starts the server twice over stdin/stdout and asks each time for its list of tools:

* with **every** tool group switched on and write tools allowed: ``tools`` in the file,
  each with the server's own "read only" mark (``true`` or ``false``);
* through ``scripts/grafana-mcp.sh``, the way agents get it: ``offered`` in the file.

``tests/test_grafana_mcp.py`` then compares the file with the deny rules in
``.claude/settings.json``, so a tool that a new version adds can't reach the agents
unnoticed. Listing tools sends nothing to Grafana and needs no token; the first run
downloads the server from PyPI (about 20 MB).
"""

import json
import re
import subprocess
from typing import Any

from baby_sleep.mcp_local import ROOT, START_COMMAND, TOOLS_FILE, stdio_session
from baby_sleep.ops_mcp import McpError

START_SCRIPT = ROOT / "scripts" / "grafana-mcp.sh"
# Switches that aren't tool groups: `--disable-write` and `--disable-query` cut across groups.
NOT_GROUPS = {"write", "query"}
# The first run downloads the server; after that an answer takes well under a second.
TIMEOUT_SECONDS = 180


def pinned_version() -> str:
    """The server version pinned in ``scripts/grafana-mcp.sh``."""
    match = re.search(r'^GRAFANA_MCP_VERSION="([0-9.]+)"$', START_SCRIPT.read_text(), re.M)
    if match is None:
        raise SystemExit(f"no GRAFANA_MCP_VERSION in {START_SCRIPT}")
    return match.group(1)


def all_groups(server: list[str]) -> list[str]:
    """Every tool group the server knows, read from its ``--disable-<group>`` options."""
    usage = subprocess.run(  # noqa: S603 - fixed command: the pinned server's own help
        [*server, "--help"], capture_output=True, text=True, check=False, timeout=TIMEOUT_SECONDS
    )
    found = re.findall(r"^\s+-disable-([a-z0-9]+)$", usage.stdout + usage.stderr, re.M)
    groups = sorted(set(found) - NOT_GROUPS)
    if not groups:
        # A later version may print its help differently; a short list must not be written.
        raise SystemExit("no tool group found in the server's --help: check its output by hand")
    return groups


def list_tools(command: list[str]) -> list[dict[str, Any]]:
    """Start an MCP server, do the handshake, return its tools, stop it."""
    try:
        with stdio_session(command, TIMEOUT_SECONDS) as session:
            tools: list[dict[str, Any]] = session.request("tools/list", {})["tools"]
    except McpError as e:
        raise SystemExit(f"{' '.join(command)}: {e}") from e
    return tools


def main() -> None:
    """Ask the pinned server for its tools both ways and write the file."""
    version = pinned_version()
    server = ["uvx", "--quiet", f"mcp-grafana=={version}", "--usage-stats", "disabled"]
    groups = all_groups(server)
    everything = list_tools([*server, "--enabled-tools", ",".join(groups)])
    offered = list_tools(START_COMMAND)
    snapshot: dict[str, Any] = {
        "about": "Written by scripts/grafana_mcp_tools.py; don't edit by hand.",
        "server": "mcp-grafana",
        "version": version,
        "groups": groups,
        "offered": sorted(tool["name"] for tool in offered),
        # The server's own "read only" mark per tool; a tool without one counts as a write tool.
        "tools": {
            tool["name"]: bool(tool.get("annotations", {}).get("readOnlyHint", False))
            for tool in sorted(everything, key=lambda tool: tool["name"])
        },
    }
    writes = sum(1 for read_only in snapshot["tools"].values() if not read_only)
    TOOLS_FILE.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(
        f"mcp-grafana {version}: {len(everything)} tools ({writes} not read-only), "
        f"{len(offered)} offered to the agents -> {TOOLS_FILE.relative_to(ROOT)}"
    )


if __name__ == "__main__":
    main()
