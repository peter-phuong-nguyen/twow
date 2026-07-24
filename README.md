# Market Data Dashboard

A starter monorepo for a highly available market data dashboard built with a Node.js API gateway, a Python market-data service, and an AngularJS frontend.

## Goals

- High availability through stateless services behind a reverse proxy
- Low latency by keeping the UI static and the backend cache-friendly
- Easy horizontal scaling for Node and Python services
- Maintainable separation of concerns between gateway, analytics, and UI
- Alpaca integration for stock and option pricing
- Interactive chart-based visualization in the browser

## Repository layout

- `apps/api-gateway`: Node.js edge API and request orchestration
- `services/market-analytics`: Python service that talks to Alpaca and normalizes data
- `frontend/web`: AngularJS single-page client with Chart.js visualization
- `ops`: Docker Compose and NGINX reverse-proxy assets
- `docs`: Architecture notes and scaling guidance

## Architecture

1. `nginx` serves the AngularJS frontend and routes `/api/*` traffic to the Node gateway.
2. The Node gateway handles CORS, request validation, health checks, and service-to-service routing.
3. The Python service calls Alpaca Market Data endpoints for stock and option bars plus latest quotes.
4. The frontend renders normalized time-series data and current bid/ask values on a chart.

## Alpaca endpoints wired in

- Stock bars: `/v2/stocks/bars`
- Stock latest quotes: `/v2/stocks/quotes/latest`
- Option bars: `/v1beta1/options/bars`
- Option latest quotes: `/v1beta1/options/quotes/latest`

## Prerequisites

- Node.js 20+
- Python 3.11+
- Docker Desktop optional for containerized local runs
- Alpaca API credentials

## Local development

1. Copy `.env.example` to `.env` and add your Alpaca credentials.
2. Start the Python service.
3. Start the Node gateway.
4. Serve the frontend with any static file server or via Docker Compose.

### Python service

```powershell
cd services/market-analytics
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Node gateway

```powershell
cd apps/api-gateway
npm install
npm run dev
```

### Frontend

You can open `frontend/web/index.html` directly for quick inspection, but a static server is recommended for browser consistency.

## Docker Compose

```powershell
cd ops
docker compose up --build
```

The app will be available at `http://localhost:8081` and the gateway health endpoint at `http://localhost:8080/health`.

## What is included

- Health endpoints for gateway and Python service
- Query-driven market series API
- AngularJS form for stock or option symbol lookups
- Chart.js line chart based on close prices from Alpaca bars
- NGINX reverse proxy ready for multi-instance deployment

## What is not included yet

- Real-time WebSocket streaming
- Distributed cache such as Redis
- Authentication for end users
- CI/CD pipeline and Kubernetes manifests

See `docs/architecture.md` for the recommended next production steps.
