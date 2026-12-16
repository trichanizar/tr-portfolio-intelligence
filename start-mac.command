#!/bin/bash
# Double-click to open the dashboard. Closing this window (or Ctrl+C) stops the local server.
cd "$(dirname "$0")" || exit 1

# First run: create the Python environment (Python 3.10+ preferred, needed for the Claude MCP server)
if [ ! -x .venv/bin/python ]; then
  PY=""
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "Python 3 is not installed. Get it from https://www.python.org/downloads/ then run this file again."
    read -r -p "Press Enter to close"; exit 1
  fi
  echo "First-time setup with $PY (1-2 minutes, needs internet)..."
  "$PY" -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r requirements.txt \
    || { rm -rf .venv; echo "Setup failed."; read -r -p "Press Enter to close"; exit 1; }
fi

exec .venv/bin/python -u -m tracker.serve --port 8765 --open
