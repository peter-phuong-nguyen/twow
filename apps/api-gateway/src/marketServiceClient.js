const { config } = require("./config");

async function getMarketSeries(query) {
  const params = new URLSearchParams();

  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  });

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), config.requestTimeoutMs);

  try {
    const response = await fetch(
      `${config.marketAnalyticsUrl}/v1/market/series?${params.toString()}`,
      {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "application/json"
        }
      }
    );

    const payload = await response.json().catch(() => ({ detail: "Invalid JSON response" }));

    if (!response.ok) {
      const error = new Error(payload.detail || "Market service request failed");
      error.statusCode = response.status;
      throw error;
    }

    return payload;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function getMarketFundamentals(query) {
  const params = new URLSearchParams();

  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  });

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), config.requestTimeoutMs);

  try {
    const response = await fetch(
      `${config.marketAnalyticsUrl}/v1/market/fundamentals?${params.toString()}`,
      {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "application/json"
        }
      }
    );

    const payload = await response.json().catch(() => ({ detail: "Invalid JSON response" }));

    if (!response.ok) {
      const error = new Error(payload.detail || "Market fundamentals request failed");
      error.statusCode = response.status;
      throw error;
    }

    return payload;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function getMarketOptionsFlow(query) {
  const params = new URLSearchParams();

  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  });

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), config.requestTimeoutMs);

  try {
    const response = await fetch(
      `${config.marketAnalyticsUrl}/v1/market/options-flow?${params.toString()}`,
      {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "application/json"
        }
      }
    );

    const payload = await response.json().catch(() => ({ detail: "Invalid JSON response" }));

    if (!response.ok) {
      const error = new Error(payload.detail || "Market options flow request failed");
      error.statusCode = response.status;
      throw error;
    }

    return payload;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function getRawOptionsSymbols(query) {
  const params = new URLSearchParams();

  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  });

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), config.requestTimeoutMs);

  try {
    const response = await fetch(
      `${config.marketAnalyticsUrl}/v1/market/options-raw/symbols?${params.toString()}`,
      {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "application/json"
        }
      }
    );

    const payload = await response.json().catch(() => ({ detail: "Invalid JSON response" }));

    if (!response.ok) {
      const error = new Error(payload.detail || "Raw options symbols request failed");
      error.statusCode = response.status;
      throw error;
    }

    return payload;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function getRawOptions(query) {
  const params = new URLSearchParams();

  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  });

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), config.requestTimeoutMs);

  try {
    const response = await fetch(
      `${config.marketAnalyticsUrl}/v1/market/options-raw?${params.toString()}`,
      {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "application/json"
        }
      }
    );

    const payload = await response.json().catch(() => ({ detail: "Invalid JSON response" }));

    if (!response.ok) {
      const error = new Error(payload.detail || "Raw options request failed");
      error.statusCode = response.status;
      throw error;
    }

    return payload;
  } finally {
    clearTimeout(timeoutId);
  }
}

module.exports = {
  getMarketSeries,
  getMarketFundamentals,
  getMarketOptionsFlow,
  getRawOptionsSymbols,
  getRawOptions
};
