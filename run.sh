#!/usr/bin/env bash
# FindThat launcher for Linux (macOS uses run.command, Windows run.bat).
# First run: creates .venv and installs requirements. Then: starts the app.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
if [ ! -x .venv/bin/python ]; then
  echo "First start: setting up FindThat (a few minutes)..."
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
exec .venv/bin/python -m streamlit run app.py
