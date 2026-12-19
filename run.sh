#!/usr/bin/env bash
# FindThat launcher for Linux (macOS uses run.command, Windows run.bat).
# First run: creates .venv and installs requirements. Then: starts the app.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  # FindThat needs Python 3.10+; macOS's built-in python3 is often 3.9.
  PY=""
  for candidate in ${PYTHON:-} python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      PY=$candidate
      break
    fi
  done
  if [ -z "$PY" ]; then
    echo "FindThat needs Python 3.10 or newer: https://www.python.org/downloads/"
    exit 1
  fi
  echo "First start: setting up FindThat with $PY (a few minutes)..."
  "$PY" -m venv .venv
fi

# Reinstall only when requirements.txt changed.
STAMP=.venv/.requirements.sha
NEW=$(sha256sum requirements.txt 2>/dev/null || shasum -a 256 requirements.txt)
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$NEW" ]; then
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
  echo "$NEW" > "$STAMP"
fi
if [ "${1:-}" = "desktop" ]; then
  exec .venv/bin/python -m desktop
fi
exec .venv/bin/python -m streamlit run app.py
