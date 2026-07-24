# Architecture Notes

## Service split

- AngularJS frontend: static assets only, fronted by NGINX
- Node.js API gateway: edge concerns, validation, routing, request shaping
- Python market service: Alpaca integration and market-data normalization

This separation keeps the web tier simple, lets Node focus on edge/API orchestration, and gives Python the room for later quantitative logic such as greeks, indicators, and signal generation.

## High availability

- Keep both backend services stateless.
- Put NGINX or a cloud load balancer in front of multiple Node gateway instances.
- Scale Python market-service instances independently based on request rate.
- Add Redis for shared caching and rate-limit smoothing once traffic increases.
- Use readiness and liveness probes on `/health`.

## Low latency

- Serve static frontend assets directly from NGINX.
- Keep Node gateway logic thin.
- Normalize data once in Python and send only the shape the UI needs.
- Cache frequently requested symbol/timeframe combinations at the gateway or with Redis.
- Prefer Alpaca real-time feeds where your subscription allows it.

## Maintainability

- Use a single ingress contract: `/api/v1/market/series`.
- Keep Alpaca-specific logic isolated inside the Python service.
- Keep environment variables centralized in `.env`.
- Add contract tests between the gateway and Python service before expanding features.

## Recommended production next steps

1. Add Redis for response caching and shared rate-limit protection.
2. Add OpenTelemetry tracing across NGINX, Node, and Python.
3. Add option chain browsing instead of requiring full contract symbols.
4. Add WebSocket or SSE streaming for near-real-time chart updates.
5. Containerize with health checks in your deployment platform and autoscale from CPU plus latency metrics.
