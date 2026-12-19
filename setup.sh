#!/usr/bin/env bash
# Creates the virtual environment and installs dependencies (Python 3.12+ required).
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && \
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
      PY="$candidate"
      break
    fi
  done
fi

if [ -z "$PY" ]; then
  echo "Python 3.12 or later is required (Agent Control SDK). Install it with: brew install python@3.12"
  exit 1
fi

echo "Using $($PY --version)"
if [ ! -d venv ]; then
  "$PY" -m venv venv
fi

source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example. Fill in the keys before running."
fi

echo ""
echo "Setup complete. Next: source venv/bin/activate && python scripts/smoke_test.py"