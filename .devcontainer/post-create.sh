#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ ! -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/.env.example" ]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
fi

echo "[devcontainer] Installing API gateway dependencies..."
cd "$ROOT_DIR/apps/api-gateway"
npm install

echo "[devcontainer] Creating Python virtual environment..."
cd "$ROOT_DIR/services/market-analytics"
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt

echo "[devcontainer] Dependency setup complete."
