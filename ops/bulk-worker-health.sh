#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKER_DIR="$ROOT_DIR/services/market-analytics"
ENV_FILE="$ROOT_DIR/.env"
PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
PID_FILE="/tmp/dcp-bulk-worker.pid"
LOG_FILE="/tmp/dcp-bulk-worker.log"

load_env() {
  if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
  fi

  if [[ -z "${MONGODB_URI:-}" ]]; then
    MONGODB_URI="mongodb://host.docker.internal:27017"
  fi
}

is_running() {
  if [[ ! -f "$PID_FILE" ]]; then
    return 1
  fi

  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -z "$pid" ]]; then
    return 1
  fi

  if kill -0 "$pid" 2>/dev/null; then
    return 0
  fi

  return 1
}

print_status() {
  if is_running; then
    echo "bulk-worker status: RUNNING (pid $(cat "$PID_FILE"))"
    return 0
  fi

  echo "bulk-worker status: STOPPED"
  return 1
}

start_worker() {
  if [[ ! -x "$PYTHON_BIN" ]]; then
    echo "Cannot start bulk-worker: missing python at $PYTHON_BIN"
    exit 1
  fi

  load_env
  mkdir -p "$(dirname "$LOG_FILE")"

  (
    cd "$WORKER_DIR"
    nohup env MONGODB_URI="$MONGODB_URI" "$PYTHON_BIN" -m app.bulk_worker >>"$LOG_FILE" 2>&1 &
    echo $! >"$PID_FILE"
  )

  sleep 1
  if is_running; then
    echo "bulk-worker started (pid $(cat "$PID_FILE"))"
    echo "log file: $LOG_FILE"
    return 0
  fi

  echo "bulk-worker failed to start. Check log: $LOG_FILE"
  return 1
}

stop_worker() {
  if ! is_running; then
    echo "bulk-worker already stopped"
    rm -f "$PID_FILE"
    return 0
  fi

  local pid
  pid="$(cat "$PID_FILE")"
  kill "$pid" 2>/dev/null || true

  for _ in 1 2 3 4 5; do
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$PID_FILE"
      echo "bulk-worker stopped"
      return 0
    fi
    sleep 1
  done

  kill -9 "$pid" 2>/dev/null || true
  rm -f "$PID_FILE"
  echo "bulk-worker force-stopped"
}

usage() {
  echo "Usage: $(basename "$0") [health|restart|start|stop]"
}

command="${1:-health}"

case "$command" in
  health)
    print_status
    ;;
  start)
    start_worker
    ;;
  stop)
    stop_worker
    ;;
  restart)
    stop_worker
    start_worker
    ;;
  *)
    usage
    exit 2
    ;;
esac
