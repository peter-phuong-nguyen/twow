#!/usr/bin/env bash
set -euo pipefail

check_http() {
  local name="$1"
  local url="$2"

  if python3 - "$url" >/dev/null 2>&1 <<'PY'
import sys
import urllib.request

url = sys.argv[1]
try:
    with urllib.request.urlopen(url, timeout=3) as response:
        raise SystemExit(0 if 200 <= response.status < 300 else 1)
except Exception:
    raise SystemExit(1)
PY
  then
    echo "[health-check] OK   $name ($url)"
    return 0
  fi

  echo "[health-check] FAIL $name ($url)"
  return 1
}

check_process() {
  local name="$1"
  local pattern="$2"

  if pgrep -f "$pattern" >/dev/null 2>&1; then
    echo "[health-check] OK   process $name"
    return 0
  fi

  echo "[health-check] FAIL process $name"
  return 1
}

failures=0

check_http "market-analytics" "http://127.0.0.1:8000/health" || failures=$((failures + 1))
check_http "api-gateway" "http://127.0.0.1:8080/health" || failures=$((failures + 1))
check_http "frontend-web" "http://127.0.0.1:8081/" || failures=$((failures + 1))
check_process "options-raw-cron" "python -m app.options_raw_cron|.venv/bin/python -m app.options_raw_cron" || failures=$((failures + 1))

if [ "$failures" -eq 0 ]; then
  echo "[health-check] All checks passed."
  exit 0
fi

echo "[health-check] $failures check(s) failed."
exit 1