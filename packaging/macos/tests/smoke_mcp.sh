#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  echo "Usage: $0 /path/to/ModelingBackend READ_ONLY_TOOL_NAME [JSON_OBJECT_ARGUMENTS]" >&2
  exit 2
fi

if [[ -n "${PYTHON:-}" ]]; then
  CLIENT_PYTHON="$PYTHON"
elif [[ -n "${VENV:-}" ]]; then
  CLIENT_PYTHON="$VENV/bin/python"
else
  echo "Set VENV or PYTHON to an environment with mcp==1.30.0 installed." >&2
  exit 2
fi

if ! command -v "$CLIENT_PYTHON" >/dev/null 2>&1; then
  echo "MCP client Python was not found: $CLIENT_PYTHON" >&2
  exit 2
fi

BACKEND="$1"
TOOL_NAME="$2"
ARGUMENTS_JSON='{}'
if [[ $# -eq 3 ]]; then
  ARGUMENTS_JSON="$3"
fi

exec "$CLIENT_PYTHON" "$(dirname "$0")/smoke_mcp.py" \
  "$BACKEND" "$TOOL_NAME" "$ARGUMENTS_JSON"
