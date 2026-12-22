#!/usr/bin/env bash
# Starts Grafana's MCP server (mcp-grafana, Apache-2.0) for the agents (.mcp.json, docs/MCP.md).
#
# Why a script and not a plain `uvx` line in .mcp.json (the same reasons as playwright-mcp.sh):
# * The version is pinned, so a new release can't change the agents' tools overnight.
#   To bump it: change it here, run `uv run python scripts/grafana_mcp_tools.py` (it rewrites
#   grafana/mcp-tools.json), add any new tool to the deny rules in .claude/settings.json
#   (tests/test_grafana_mcp.py says which), and note it in the PR.
# * The limits are in one place: only four tool groups, no write tools, no usage report.
#
# The token is not here and not in .mcp.json. In the cloud environment `baby-sleep-app` the
# network proxy adds the service account's token to every request for the stack, so this
# process never sees it. On a PC the server reads GRAFANA_SERVICE_ACCOUNT_TOKEN from the
# shell it was started from (docs/MCP.md, "On your PC"); without one Grafana answers 401.
set -euo pipefail

GRAFANA_MCP_VERSION="2.10.0"
# The project's Grafana Cloud stack (the same address as project_metrics/grafana.py).
export GRAFANA_URL="https://tinymonorail3193.grafana.net"

args=(
  # Dashboards, folders, searching and the list of data sources: nothing else is loaded
  # (no alerting, incidents, on-call, Loki, Prometheus, SQL or other queries, admin, raw
  # API requests, snapshots, annotations, plugins).
  --enabled-tools "search,datasource,dashboard,folder"
  # Read-only: the server leaves out its create/update tools (update_dashboard,
  # create_folder, create_datasource, update_datasource).
  --disable-write
  # The server reports anonymous usage statistics to Grafana Labs unless told not to.
  --usage-stats disabled
)

# Settings the server would also read from the environment. Each could undo a limit above,
# so none is passed on, whatever the shell or the environment holds:
# * GRAFANA_MCP_CONFIG: a file that selects tools; its allow list is added to the options,
#   so it can bring a write tool back in spite of --disable-write.
# * GRAFANA_EXTRA_HEADERS, GRAFANA_ORG_ID: other headers or another organisation on every call.
# * GRAFANA_ALLOW_CROSS_ORIGIN_REDIRECTS: lets a redirect carry the token to another host.
# * OTEL_EXPORTER_OTLP_*: sends the server's logs and traces to another address.
unset GRAFANA_MCP_CONFIG GRAFANA_EXTRA_HEADERS GRAFANA_ORG_ID GRAFANA_ALLOW_CROSS_ORIGIN_REDIRECTS
for name in "${!OTEL_EXPORTER_OTLP_@}"; do
  unset "$name"
done

exec uvx --quiet "mcp-grafana==${GRAFANA_MCP_VERSION}" "${args[@]}"
