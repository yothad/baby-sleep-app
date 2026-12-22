"""Write ``grafana/mcp-tools.json``: every tool of the pinned Grafana MCP server.

Run it after changing the version or the options in ``scripts/grafana-mcp.sh``::

    python3 scripts/grafana_mcp_tools.py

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
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
START_SCRIPT = ROOT / "scripts" / "grafana-mcp.sh"
SNAPSHOT = ROOT / "grafana" / "mcp-tools.json"
PROTOCOL_VERSION = "2025-06-18"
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
    with subprocess.Popen(  # noqa: S603 - fixed commands: the pinned server, our start script
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=ROOT
    ) as server:
        if server.stdin is None or server.stdout is None:
            raise SystemExit("the server has no stdin/stdout")
        to_server, from_server = server.stdin, server.stdout
        # A server that never answers must not hang the script: stop it after the time limit,
        # which ends the reading below.
        watchdog = threading.Timer(TIMEOUT_SECONDS, server.kill)
        watchdog.daemon = True
        watchdog.start()

        def send(message: dict[str, Any]) -> None:
            to_server.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            to_server.flush()

        def answer(request_id: int) -> dict[str, Any]:
            for line in from_server:
                body: dict[str, Any] = json.loads(line)
                if body.get("id") == request_id:
                    result: dict[str, Any] = body["result"]
                    return result
            raise SystemExit(
                f"the server stopped, or gave no answer in {TIMEOUT_SECONDS} s: {' '.join(command)}"
            )

        client = {"name": "grafana_mcp_tools", "version": "1"}
        params = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": client}
        send({"id": 1, "method": "initialize", "params": params})
        answer(1)
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": "tools/list"})
        tools: list[dict[str, Any]] = answer(2)["tools"]
        watchdog.cancel()
        server.terminate()
    return tools


def main() -> None:
    """Ask the pinned server for its tools both ways and write the file."""
    version = pinned_version()
    server = ["uvx", "--quiet", f"mcp-grafana=={version}", "--usage-stats", "disabled"]
    groups = all_groups(server)
    everything = list_tools([*server, "--enabled-tools", ",".join(groups)])
    offered = list_tools(["bash", str(START_SCRIPT)])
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
    SNAPSHOT.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(
        f"mcp-grafana {version}: {len(everything)} tools ({writes} not read-only), "
        f"{len(offered)} offered to the agents -> {SNAPSHOT.relative_to(ROOT)}"
    )


if __name__ == "__main__":
    main()
