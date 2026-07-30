#!/usr/bin/env bash
set -euo pipefail

timeout_seconds=180
poll_seconds=2

while [[ $# -gt 0 ]]; do
  case "$1" in
    --timeout-seconds)
      timeout_seconds="$2"
      shift 2
      ;;
    --poll-seconds)
      poll_seconds="$2"
      shift 2
      ;;
    *)
      echo "[devcontainer] Unknown argument: $1"
      exit 2
      ;;
  esac
done

poll_seconds=$((poll_seconds > 0 ? poll_seconds : 1))
timeout_seconds=$((timeout_seconds > 5 ? timeout_seconds : 5))

is_docker_ready() {
  docker info >/dev/null 2>&1
}

start_docker_linux() {
  local requested=false

  # Docker Desktop on Linux exposes this command.
  if command -v docker-desktop >/dev/null 2>&1; then
    if nohup setsid docker-desktop >/dev/null 2>&1 < /dev/null & then
      requested=true
    fi
  fi

  # Try user-level services first to avoid requiring sudo.
  if command -v systemctl >/dev/null 2>&1; then
    if systemctl --user start docker-desktop >/dev/null 2>&1; then
      requested=true
    fi

    if systemctl --user start docker >/dev/null 2>&1; then
      requested=true
    fi
  fi

  if [[ "$requested" == true ]]; then
    echo "[devcontainer] Docker start requested (Linux host)."
  else
    echo "[devcontainer] Could not auto-start Docker on Linux host."
    echo "[devcontainer] Start Docker manually, then reopen in container."
  fi
}

start_docker_macos() {
  if open -ga Docker >/dev/null 2>&1; then
    echo "[devcontainer] Docker start requested (macOS host)."
  else
    echo "[devcontainer] Could not auto-start Docker on macOS host."
    echo "[devcontainer] Start Docker manually, then reopen in container."
  fi
}

if ! command -v docker >/dev/null 2>&1; then
  echo "[devcontainer] Docker CLI is not installed on host."
  exit 1
fi

if is_docker_ready; then
  echo "[devcontainer] Docker is ready."
  exit 0
fi

case "$(uname -s)" in
  Linux)
    start_docker_linux
    ;;
  Darwin)
    start_docker_macos
    ;;
  *)
    echo "[devcontainer] Unsupported host OS for this script."
    ;;
esac

start_ts="$(date +%s)"
while true; do
  if is_docker_ready; then
    echo "[devcontainer] Docker engine is ready."
    exit 0
  fi

  if (( $(date +%s) - start_ts >= timeout_seconds )); then
    break
  fi

  sleep "$poll_seconds"
done

echo "[devcontainer] Timed out waiting for Docker engine after ${timeout_seconds}s."
echo "[devcontainer] Verify Docker is running, then retry: Dev Containers: Rebuild and Reopen in Container"
exit 1