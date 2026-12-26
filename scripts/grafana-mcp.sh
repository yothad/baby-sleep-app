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

# The only variables passed on. Everything else a session holds stays out: secrets the
# server has no use for (LLM_API_KEY, GH_TOKEN, ...), and settings that could undo a limit
# above: GRAFANA_MCP_CONFIG (a file that can bring a write tool back in spite of
# --disable-write), GRAFANA_EXTRA_HEADERS and GRAFANA_ORG_ID (other headers or another
# organisation), GRAFANA_ALLOW_CROSS_ORIGIN_REDIRECTS (a redirect could carry the token to
# another host) and OTEL_EXPORTER_OTLP_* (sends logs and traces to another address).
keep=(
  PATH HOME USER LANG LC_ALL TMPDIR TMP TEMP
  # The network: the environment's proxy and its certificate.
  HTTPS_PROXY HTTP_PROXY NO_PROXY https_proxy http_proxy no_proxy SSL_CERT_FILE SSL_CERT_DIR
  # Where uv keeps its downloads, and which certificates it trusts.
  XDG_CACHE_HOME XDG_DATA_HOME UV_CACHE_DIR UV_PYTHON_INSTALL_DIR UV_NATIVE_TLS UV_SYSTEM_CERTS
  # Windows needs these to start programs and to find its folders.
  SYSTEMROOT USERPROFILE APPDATA LOCALAPPDATA
  # The address above, and the token on a PC (not set in the cloud).
  GRAFANA_URL GRAFANA_SERVICE_ACCOUNT_TOKEN GRAFANA_SERVICE_ACCOUNT_TOKEN_FILE
)
# Not `env -i NAME=value ...`: that would show the token in the list of processes.
for name in $(compgen -e); do
  [[ " ${keep[*]} " == *" $name "* ]] || export -n "$name"
done

exec uvx --quiet "mcp-grafana==${GRAFANA_MCP_VERSION}" "${args[@]}"
