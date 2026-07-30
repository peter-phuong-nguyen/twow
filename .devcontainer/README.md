# Dev Container

This project includes a dev container that installs dependencies once and starts all local servers whenever the container starts.

Before the container starts, `.devcontainer/wait-for-docker.sh` runs on the host and waits for Docker to be ready. If Docker is not running, it attempts to start Docker automatically.

## What starts automatically

- `mongodb` on port `27017` (via `docker compose`) when Docker is available
- `market-analytics` on port `8000`
- `api-gateway` on port `8080`
- static `frontend/web` on port `8081`
- `options-raw-cron` background worker

## Logs

Startup logs are written to `.devcontainer/logs/`:

- `.devcontainer/logs/mongodb.log`
- `.devcontainer/logs/market-analytics.log`
- `.devcontainer/logs/api-gateway.log`
- `.devcontainer/logs/frontend-web.log`
- `.devcontainer/logs/options-raw-cron.log`
