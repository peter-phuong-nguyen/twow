const path = require("path");
const dotenv = require("dotenv");

dotenv.config({ path: path.resolve(__dirname, "../../../.env") });

const config = {
  port: Number(process.env.PORT || 8080),
  marketAnalyticsUrl: process.env.MARKET_ANALYTICS_URL || "http://localhost:8000",
  corsOrigin: process.env.CORS_ORIGIN || "*",
  requestTimeoutMs: Number(process.env.REQUEST_TIMEOUT_MS || 10000)
};

function validateConfig() {
  if (!config.marketAnalyticsUrl) {
    throw new Error("MARKET_ANALYTICS_URL is required");
  }
}

module.exports = {
  config,
  validateConfig
};
