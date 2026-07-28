const express = require("express");
const cors = require("cors");
const morgan = require("morgan");
const { config, validateConfig } = require("./config");
const {
  getMarketSeries,
  getMarketFundamentals,
  getMarketOptionsFlow,
  getRawOptionsSymbols,
  getRawOptions
} = require("./marketServiceClient");

validateConfig();

const app = express();

app.use(cors({ origin: config.corsOrigin === "*" ? true : config.corsOrigin }));
app.use(express.json());
app.use(morgan("dev"));

app.get("/health", (_request, response) => {
  response.json({
    service: "api-gateway",
    status: "ok"
  });
});

app.get("/api/v1/market/series", async (request, response) => {
  const symbol = (request.query.symbol || "").trim();
  const assetType = (request.query.assetType || "stock").trim().toLowerCase();

  if (!symbol) {
    return response.status(400).json({ detail: "Query parameter 'symbol' is required." });
  }

  if (!["stock", "option"].includes(assetType)) {
    return response.status(400).json({ detail: "Query parameter 'assetType' must be 'stock' or 'option'." });
  }

  try {
    const payload = await getMarketSeries({
      asset_type: assetType,
      symbol,
      timeframe: request.query.timeframe || "1Min",
      limit: request.query.limit || "120",
      start: request.query.start,
      end: request.query.end,
      feed: request.query.feed,
      currency: request.query.currency
    });

    return response.json(payload);
  } catch (error) {
    const statusCode = error.statusCode || 502;
    return response.status(statusCode).json({
      detail: error.message || "Unable to retrieve market data."
    });
  }
});

app.get("/api/v1/market/fundamentals", async (request, response) => {
  const symbol = (request.query.symbol || "").trim();

  if (!symbol) {
    return response.status(400).json({ detail: "Query parameter 'symbol' is required." });
  }

  try {
    const payload = await getMarketFundamentals({
      symbol,
      feed: request.query.feed,
      currency: request.query.currency,
      mode: request.query.mode
    });

    return response.json(payload);
  } catch (error) {
    const statusCode = error.statusCode || 502;
    return response.status(statusCode).json({
      detail: error.message || "Unable to retrieve market fundamentals."
    });
  }
});

app.get("/api/v1/market/options-flow", async (request, response) => {
  const symbol = (request.query.symbol || "").trim();

  if (!symbol) {
    return response.status(400).json({ detail: "Query parameter 'symbol' is required." });
  }

  try {
    const payload = await getMarketOptionsFlow({
      symbol,
      window: request.query.window,
      expiration_filter: request.query.expirationFilter || request.query.expiration_filter,
      premium_filter: request.query.premiumFilter || request.query.premium_filter,
      flow_filter: request.query.flowFilter || request.query.flow_filter,
      feed: request.query.feed,
      currency: request.query.currency
    });

    return response.json(payload);
  } catch (error) {
    const statusCode = error.statusCode || 502;
    return response.status(statusCode).json({
      detail: error.message || "Unable to retrieve options flow."
    });
  }
});

app.get("/api/v1/market/options-raw/symbols", async (request, response) => {
  try {
    const payload = await getRawOptionsSymbols({
      date: request.query.date
    });

    return response.json(payload);
  } catch (error) {
    const statusCode = error.statusCode || 502;
    return response.status(statusCode).json({
      detail: error.message || "Unable to retrieve raw options symbols."
    });
  }
});

app.get("/api/v1/market/options-raw", async (request, response) => {
  const symbol = (request.query.symbol || "").trim();

  if (!symbol) {
    return response.status(400).json({ detail: "Query parameter 'symbol' is required." });
  }

  try {
    const payload = await getRawOptions({
      symbol,
      date: request.query.date,
      limit: request.query.limit
    });

    return response.json(payload);
  } catch (error) {
    const statusCode = error.statusCode || 502;
    return response.status(statusCode).json({
      detail: error.message || "Unable to retrieve raw options."
    });
  }
});

app.listen(config.port, () => {
  console.log(`api-gateway listening on port ${config.port}`);
});
