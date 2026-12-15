#!/usr/bin/env bash
# Starts the Playwright MCP server for the agents (.mcp.json, docs/MCP.md).
#
# Why a script and not a plain `npx` line in .mcp.json:
# * The version is pinned, so a new release can't change the agents' tools overnight.
#   Bump it on purpose (`npm view @playwright/mcp version`) and note it in the PR.
# * It reuses the Chromium that the browser tests already use (`uv run playwright install
#   chromium`), so the server doesn't try to download its own browser, which the cloud
#   environment's network may not allow.
# * It sets the options in one place: a phone-sized window (360 x 780, like tests/e2e),
#   no window (headless), a fresh profile every time (isolated), screenshots into a temp
#   folder that is never committed, and the production app blocked.
set -euo pipefail

PLAYWRIGHT_MCP_VERSION="0.0.87"
# The production app and its Supabase project: QA tests the local app and staging only
# (CLAUDE.md rule 1). Not a security boundary on its own, a guard against mistakes.
BLOCKED="https://baby-sleep-slmp.onrender.com;https://wmmvbmusovafxitzsrhi.supabase.co"
OUT_DIR="${TMPDIR:-/tmp}/playwright-mcp"
mkdir -p "$OUT_DIR"

args=(
  --headless
  --isolated
  --browser chromium
  --viewport-size "360x780"
  --output-dir "$OUT_DIR"
  --blocked-origins "$BLOCKED"
)

# Newest full Chromium that Playwright installed, if any (cloud sessions have one).
browsers_dir="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
chrome="$(ls -d "$browsers_dir"/chromium-*/chrome-linux*/chrome 2>/dev/null | sort -V | tail -n 1 || true)"
if [[ -n "$chrome" && -x "$chrome" ]]; then
  args+=(--executable-path "$chrome")
fi

exec npx -y "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" "${args[@]}"
