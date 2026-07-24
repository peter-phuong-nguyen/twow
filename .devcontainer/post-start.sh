#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="$ROOT_DIR/.devcontainer/logs"
mkdir -p "$LOG_DIR"

wait_for_port() {
  local host="$1"
  local port="$2"
  local timeout_secs="${3:-45}"
  local start_ts

  start_ts="$(date +%s)"
  while true; do
    if python3 - "$host" "$port" >/dev/null 2>&1 <<'PY'
import socket
import sys

host = sys.argv[1]
port = int(sys.argv[2])
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.settimeout(0.5)
try:
    sock.connect((host, port))
    raise SystemExit(0)
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PY
    then
      return 0
    fi

    if [ $(( $(date +%s) - start_ts )) -ge "$timeout_secs" ]; then
      return 1
    fi

    sleep 1
  done
}

start_mongodb_if_possible() {
  local mongo_log="$LOG_DIR/mongodb.log"

  if wait_for_port "127.0.0.1" "27017" 1; then
    echo "[devcontainer] mongodb already reachable on localhost:27017."
    return
  fi

  if ! command -v docker >/dev/null 2>&1; then
    echo "[devcontainer] docker is unavailable; skipping mongodb startup."
    return
  fi

  if ! docker info >/dev/null 2>&1; then
    echo "[devcontainer] docker daemon is not ready; skipping mongodb startup."
    return
  fi

  echo "[devcontainer] Starting mongodb via docker compose..."
  (
    cd "$ROOT_DIR/ops"
    docker compose up -d mongodb
  ) >>"$mongo_log" 2>&1 || {
    echo "[devcontainer] Failed to start mongodb. Check $mongo_log"
    return
  }

  if wait_for_port "127.0.0.1" "27017" 45; then
    echo "[devcontainer] mongodb is reachable on localhost:27017."
  else
    echo "[devcontainer] mongodb did not become reachable. Check $mongo_log"
  fi
}

start_if_not_running() {
  local name="$1"
  local pattern="$2"
  local cmd="$3"
  local log_file="$4"
  local health_port="$5"

  if [ -n "$health_port" ] && wait_for_port "127.0.0.1" "$health_port" 1; then
    echo "[devcontainer] $name already reachable on localhost:$health_port."
    return
  fi

  if pgrep -f "$pattern" >/dev/null 2>&1; then
    echo "[devcontainer] $name already running."
    return
  fi

  echo "[devcontainer] Starting $name..."
  nohup bash -lc "$cmd" > "$log_file" 2>&1 &

  if [ -n "$health_port" ]; then
    if wait_for_port "127.0.0.1" "$health_port" 45; then
      echo "[devcontainer] $name is ready on localhost:$health_port."
      return
    fi

    echo "[devcontainer] $name failed first readiness check; retrying once..."
    pkill -f "$pattern" >/dev/null 2>&1 || true
    nohup bash -lc "$cmd" >> "$log_file" 2>&1 &

    if wait_for_port "127.0.0.1" "$health_port" 45; then
      echo "[devcontainer] $name is ready on localhost:$health_port after retry."
    else
      echo "[devcontainer] WARNING: $name did not become ready on localhost:$health_port. Check $log_file"
    fi
  fi
}

start_mongodb_if_possible

start_if_not_running \
  "market-analytics" \
  "uvicorn app.main:app.*--port 8000" \
  "cd '$ROOT_DIR/services/market-analytics' && ./.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000" \
  "$LOG_DIR/market-analytics.log" \
  "8000"

start_if_not_running \
  "api-gateway" \
  "node --watch src/index.js" \
  "cd '$ROOT_DIR/apps/api-gateway' && npm run dev" \
  "$LOG_DIR/api-gateway.log" \
  "8080"

start_if_not_running \
  "frontend-web" \
  "python3 -m http.server 8081" \
  "cd '$ROOT_DIR/frontend/web' && python3 -m http.server 8081 --bind 0.0.0.0" \
  "$LOG_DIR/frontend-web.log" \
  "8081"

if wait_for_port "127.0.0.1" "27017" 1; then
  start_if_not_running \
    "options-raw-cron" \
    "python -m app.options_raw_cron|.venv/bin/python -m app.options_raw_cron" \
    "cd '$ROOT_DIR/services/market-analytics' && ./.venv/bin/python -m app.options_raw_cron" \
    "$LOG_DIR/options-raw-cron.log" \
    ""
else
  echo "[devcontainer] mongodb not reachable on localhost:27017; skipping options-raw-cron startup."
fi

echo "[devcontainer] Startup complete."
