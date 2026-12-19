#!/usr/bin/env bash
# Starts the Federated Multi-Agent Analyst process (separate agent and Galileo stream).
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d venv ]; then
  echo "venv not found. Run ./setup.sh first."
  exit 1
fi
source venv/bin/activate

read_env() {
  grep -E "^\$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true
}

HOST="$(read_env APP_HOST)"; HOST="${HOST:-127.0.0.1}"
PORT="$(read_env FED_APP_PORT)"; PORT="${PORT:-8011}"

if lsof -i ":$PORT" -t >/dev/null 2>&1; then
  echo "Port $PORT is already in use. Stop the previous instance with:"
  echo "  kill \$(lsof -t -i :$PORT)"
  exit 1
fi

echo "Starting Federated Multi-Agent Analyst on http://$HOST:$PORT"
exec uvicorn app.federated_main:app --host "$HOST" --port "$PORT" --reload