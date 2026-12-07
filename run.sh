#!/usr/bin/env bash
# One-step setup and run: ./run.sh
set -euo pipefail
cd "$(dirname "$0")/backend"
PY=$(command -v python3.12 || command -v python3.13 || command -v python3.11 || command -v python3)
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q -e ".[dev,drivers]"
exec .venv/bin/nexus
