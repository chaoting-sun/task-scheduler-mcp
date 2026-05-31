#!/usr/bin/env bash
# Launch the MCP Inspector against the task-scheduler server with the CORRECT
# interpreter, working directory, and logging — no matter what shell you run it from.
set -euo pipefail

# Resolve this script's directory (the scaffold/ project root) and cd into it,
# so `python -m app.mcp_server` can find the `app` package.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

VENV_PY="$HERE/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  echo "ERROR: $VENV_PY not found. Create the venv and install deps first:" >&2
  echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

# Kill any stale inspector/server so we never inherit a zombie proxy.
pkill -f "modelcontextprotocol/inspector" 2>/dev/null || true
pkill -f "app.mcp_server" 2>/dev/null || true

export MCP_LOG_FILE="${MCP_LOG_FILE:-/tmp/mcp_server.log}"
export MCP_LOG_LEVEL="${MCP_LOG_LEVEL:-DEBUG}"
: > "$MCP_LOG_FILE"   # truncate so the log only shows this run

echo "Using python : $VENV_PY"
echo "Working dir  : $HERE"
echo "Server log   : $MCP_LOG_FILE   (tail -f it in another terminal)"
echo

# IMPORTANT: open the URL the inspector prints below (it contains
# ?MCP_PROXY_AUTH_TOKEN=...). Do NOT open a bare localhost:6274.
exec npx @modelcontextprotocol/inspector "$VENV_PY" -m app.mcp_server
