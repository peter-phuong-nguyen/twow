(function () {
  "use strict";

  window.registerRawOptionsPage = function registerRawOptionsPage(vm, $scope) {
    var streamTimer = null;
    var latestLoadToken = 0;

    vm.rawOptions = {
      loading: false,
      errorMessage: "",
      symbols: [],
      selectedSymbol: "SPX",
      date: new Date().toISOString().slice(0, 10),
      limit: 200,
      streamEnabled: true,
      streamSeconds: 6,
      collection: "",
      updatedAt: "",
      allItems: [],
      items: [],
      filters: {
        expiration: "all",
        premium: "100k"
      },
      summary: {
        buyNotional: 0,
        sellNotional: 0,
        totalRows: 0
      }
    };

    vm.rawExpirationFilters = [
      { label: "TẤT CẢ", value: "all" },
      { label: "0DTE", value: "0dte" },
      { label: "NGẮN", value: "short" },
      { label: "DÀI", value: "long" }
    ];

    vm.rawPremiumFilters = [
      { label: "$100K", value: "100k" },
      { label: "$500K", value: "500k" },
      { label: "$1M", value: "1m" },
      { label: "SPR", value: "all" }
    ];

    vm.toggleRawStream = function toggleRawStream() {
      vm.rawOptions.streamEnabled = !vm.rawOptions.streamEnabled;
      if (!vm.rawOptions.streamEnabled) {
        vm.rawOptions.filters.expiration = "all";
        vm.rawOptions.filters.premium = "all";
      }
      vm.loadRawOptions(true);
    };

    vm.changeRawSymbol = function changeRawSymbol() {
      vm.loadRawOptions(true);
    };

    vm.setRawExpiration = function setRawExpiration(value) {
      vm.rawOptions.filters.expiration = value;
      applyRawFilters();
    };

    vm.setRawPremium = function setRawPremium(value) {
      vm.rawOptions.filters.premium = value;
      applyRawFilters();
    };

    vm.formatEt = function formatEt(value, mode) {
      var normalizedValue = normalizeTimestamp(value);
      var date = new Date(normalizedValue);
      var parts;
      var map = {};

      if (!normalizedValue) {
        return "-";
      }

      if (Number.isNaN(date.getTime())) {
        return "-";
      }

      parts = new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: mode === "date" ? undefined : "2-digit",
        minute: mode === "date" ? undefined : "2-digit",
        second: mode === "datetime" || mode === "clock" ? "2-digit" : undefined,
        hour12: false
      }).formatToParts(date);

      parts.forEach(function (part) {
        map[part.type] = part.value;
      });

      if (mode === "clock") {
        return map.hour + ":" + map.minute + ":" + (map.second || "00");
      }

      if (mode === "date") {
        return map.year + "-" + map.month + "-" + map.day;
      }

      if (mode === "minute") {
        return map.year + "-" + map.month + "-" + map.day + " " + map.hour + ":" + map.minute + " ET";
      }

      return map.year + "-" + map.month + "-" + map.day + " " + map.hour + ":" + map.minute + ":" + (map.second || "00") + " ET";
    };

    function normalizeTimestamp(value) {
      var text = String(value || "").trim();
      var match;
      var hasTimezone;

      if (!text) {
        return "";
      }

      hasTimezone = /([zZ]|[+-]\d{2}:\d{2})$/.test(text);
      if (/^\d{4}-\d{2}-\d{2}T/.test(text) && !hasTimezone) {
        text += "Z";
      }

      // Normalize nanosecond precision to millisecond precision for cross-browser parsing.
      match = text.match(/^(.*\.)(\d+)(Z|[+-]\d{2}:\d{2})$/i);
      if (match) {
        return match[1] + match[2].slice(0, 3).padEnd(3, "0") + match[3];
      }

      return text;
    }

    vm.loadRawOptions = function loadRawOptions(forceSymbolsRefresh) {
      var loadToken;

      vm.rawOptions.date = getEffectiveRawDate();
      vm.rawOptions.loading = true;
      vm.rawOptions.errorMessage = "";
      loadToken = latestLoadToken + 1;
      latestLoadToken = loadToken;

      var shouldRefreshSymbols = forceSymbolsRefresh || !vm.rawOptions.symbols.length;
      var pipeline = shouldRefreshSymbols ? fetchSymbols(loadToken) : Promise.resolve();

      pipeline
        .then(function () {
          return fetchRows(loadToken);
        })
        .catch(function (error) {
          if (loadToken !== latestLoadToken) {
            return;
          }
          vm.rawOptions.errorMessage = error && error.message ? error.message : "Unable to load raw options.";
        })
        .finally(function () {
          if (loadToken !== latestLoadToken) {
            return;
          }
          vm.rawOptions.loading = false;
          $scope.$applyAsync();
          ensureStream();
        });
    };

    vm.formatCompactNotional = function formatCompactNotional(value) {
      var number = Number(value || 0);
      var abs = Math.abs(number);

      if (abs >= 1000000000) {
        return "$" + (number / 1000000000).toFixed(2) + "B";
      }
      if (abs >= 1000000) {
        return "$" + (number / 1000000).toFixed(2) + "M";
      }
      if (abs >= 1000) {
        return "$" + (number / 1000).toFixed(1) + "K";
      }

      return "$" + number.toFixed(2);
    };

    function fetchSymbols(loadToken) {
      return fetch(buildSymbolsUrl())
        .then(function (response) {
          return response.json().then(function (payload) {
            if (!response.ok) {
              throw new Error(payload.detail || "Unable to load symbols.");
            }
            return payload;
          });
        })
        .then(function (payload) {
          if (loadToken !== latestLoadToken) {
            return;
          }

          vm.rawOptions.collection = payload.collection || vm.rawOptions.collection;
          vm.rawOptions.symbols = Array.from(new Set((payload.symbols || [])
            .map(function (symbol) {
              return normalizeRawSymbolForQuery(symbol);
            })
            .filter(function (symbol) {
              return Boolean(symbol);
            })));

          if (!vm.rawOptions.symbols.length) {
            vm.rawOptions.symbols = [vm.rawOptions.selectedSymbol || "SPX"];
          }

          if (vm.rawOptions.symbols.indexOf(vm.rawOptions.selectedSymbol) === -1) {
            vm.rawOptions.selectedSymbol = vm.rawOptions.symbols[0];
          }
        });
    }

    function fetchRows(loadToken) {
      var symbol = normalizeRawSymbolForQuery(vm.rawOptions.selectedSymbol);
      if (!symbol) {
        return Promise.resolve();
      }

      vm.rawOptions.selectedSymbol = symbol;

      return fetch(buildRowsUrl(symbol))
        .then(function (response) {
          return response.json().then(function (payload) {
            if (!response.ok) {
              throw new Error(payload.detail || "Unable to load raw option rows.");
            }
            return payload;
          });
        })
        .then(function (payload) {
          if (loadToken !== latestLoadToken) {
            return;
          }

          vm.rawOptions.collection = payload.collection || vm.rawOptions.collection;
          vm.rawOptions.updatedAt = payload.updated_at || "";
          vm.rawOptions.allItems = (payload.items || []).map(function (item) {
            var parsed = parseOptionSymbol(item.option_symbol, vm.rawOptions.date);
            var tradeTimestamp = item.fetched_at || "";
            var displayTimestamp = tradeTimestamp;
            var size = pickFirstFiniteNumber([
              item.trade_size,
              item.tradeSize,
              item.size,
              item.last_size,
              item.lastSize,
              item.trade_volume
            ]);
            var lastPrice = Number(item.last_price || 0);
            var bid = Number(item.bid_price || 0);
            var ask = Number(item.ask_price || 0);
            var mid = bid > 0 && ask > 0 ? (bid + ask) / 2 : 0;
            var referencePrice = lastPrice || mid || Number(item.minute_close || 0) || Number(item.day_close || 0);
            var notional = referencePrice * Math.max(1, size != null ? size : 0) * 100;
            var side = inferTradeSide(lastPrice, bid, ask);
            var flags = [];

            if ((size || 0) >= 100) {
              flags.push("BLK");
            }
            if (item.trade_timestamp) {
              flags.push("TRD");
            }
            if (!flags.length) {
              flags.push("QTE");
            }

            return {
              optionSymbol: item.option_symbol || "",
              fetchedAt: item.fetched_at || "",
              tradeTimestamp: tradeTimestamp,
              displayTimestamp: displayTimestamp,
              tradeSize: size,
              minuteTimestamp: item.minute_timestamp,
              dayTimestamp: item.day_timestamp,
              contractCode: parsed.contractCode,
              expirationShort: parsed.expirationShort,
              optionType: parsed.optionType,
              expirationBucket: parsed.expirationBucket,
              sideClass: side,
              sideFlag: side === "call" ? "B" : (side === "put" ? "S" : "-"),
              notional: notional,
              notionalText: vm.formatCompactNotional(notional),
              premiumBucket: getPremiumBucket(notional),
              flags: flags
            };
          });

        function pickFirstFiniteNumber(values) {
          var i;
          var n;
          for (i = 0; i < values.length; i += 1) {
            if (values[i] === null || values[i] === undefined || values[i] === "") {
              continue;
            }
            n = Number(values[i]);
            if (Number.isFinite(n)) {
              return n;
            }
          }
          return null;
        }

          vm.rawOptions.allItems.sort(function (a, b) {
            var bTime = new Date(b.displayTimestamp || b.fetchedAt || "").getTime();
            var aTime = new Date(a.displayTimestamp || a.fetchedAt || "").getTime();

            return bTime - aTime;
          });

          applyRawFilters();
        });
    }

    function applyRawFilters() {
      var expiration = vm.rawOptions.filters.expiration;
      var premium = vm.rawOptions.filters.premium;
      var requireTradeSize = vm.rawOptions.streamEnabled;
      var filtered = vm.rawOptions.allItems.filter(function (row) {
        if (requireTradeSize && (row.tradeSize === null || row.tradeSize <= 0)) {
          return false;
        }

        if (expiration !== "all" && row.expirationBucket !== expiration) {
          return false;
        }

        if (premium === "100k" && row.notional < 100000) {
          return false;
        }
        if (premium === "500k" && row.notional < 500000) {
          return false;
        }
        if (premium === "1m" && row.notional < 1000000) {
          return false;
        }

        return true;
      });

      vm.rawOptions.items = filtered;
      vm.rawOptions.summary.totalRows = filtered.length;
      vm.rawOptions.summary.buyNotional = filtered
        .filter(function (row) { return row.sideClass === "call"; })
        .reduce(function (total, row) { return total + row.notional; }, 0);
      vm.rawOptions.summary.sellNotional = filtered
        .filter(function (row) { return row.sideClass === "put"; })
        .reduce(function (total, row) { return total + row.notional; }, 0);
    }

    function inferTradeSide(lastPrice, bid, ask) {
      var epsilon;
      var distanceToBid;
      var distanceToAsk;

      if (!(lastPrice > 0) || !(bid > 0) || !(ask > 0) || ask < bid) {
        return "neutral";
      }

      epsilon = Math.max(0.0001, (ask - bid) * 0.1);
      if (lastPrice >= ask - epsilon) {
        return "call";
      }
      if (lastPrice <= bid + epsilon) {
        return "put";
      }

      distanceToBid = Math.abs(lastPrice - bid);
      distanceToAsk = Math.abs(lastPrice - ask);
      if (distanceToAsk < distanceToBid) {
        return "call";
      }
      if (distanceToBid < distanceToAsk) {
        return "put";
      }

      return "neutral";
    }

    function parseOptionSymbol(value, selectedDate) {
      var text = String(value || "").toUpperCase();
      var normalized = text.replace(/^O:/, "").replace(/\s+/g, "");
      var strikePart = normalized.slice(-8);
      var optionTypePart = normalized.slice(-9, -8);
      var datePart = normalized.slice(-15, -9);
      var rootPart = normalized.slice(0, -15);
      var expirationDate;
      var strike;
      var dte;

      if (
        normalized.length < 16 ||
        !/^\d{8}$/.test(strikePart) ||
        !/^[CP]$/.test(optionTypePart) ||
        !/^\d{6}$/.test(datePart) ||
        !/^[A-Z0-9]+$/.test(rootPart)
      ) {
        return {
          contractCode: text,
          expirationShort: "--/--",
          optionType: "C",
          expirationBucket: "long"
        };
      }

      expirationDate = new Date("20" + datePart.slice(0, 2) + "-" + datePart.slice(2, 4) + "-" + datePart.slice(4, 6) + "T00:00:00Z");
      strike = Number(strikePart) / 1000;
      dte = Math.round((expirationDate.getTime() - new Date(String(selectedDate || "") + "T00:00:00Z").getTime()) / 86400000);

      return {
        contractCode: formatStrike(strike) + "-" + optionTypePart,
        expirationShort: datePart.slice(2, 4) + "/" + datePart.slice(4, 6),
        optionType: optionTypePart,
        expirationBucket: getExpirationBucket(dte)
      };
    }

    function formatStrike(value) {
      if (Math.abs(value - Math.round(value)) < 0.0001) {
        return String(Math.round(value));
      }

      return value.toFixed(2);
    }

    function getExpirationBucket(dte) {
      if (dte <= 0) {
        return "0dte";
      }

      if (dte <= 30) {
        return "short";
      }

      return "long";
    }

    function getPremiumBucket(notional) {
      if (notional >= 1000000) {
        return "1m";
      }
      if (notional >= 500000) {
        return "500k";
      }
      if (notional >= 100000) {
        return "100k";
      }
      return "all";
    }

    function normalizeRawSymbolForQuery(value) {
      var text = String(value || "").toUpperCase().trim().replace(/^O:/, "");
      var occMatch = text.match(/^([A-Z0-9]+)(\d{6})([CP])(\d{8})$/);

      if (!text) {
        return "";
      }

      if (occMatch) {
        return occMatch[1];
      }

      return text;
    }

    function getEffectiveRawDate() {
      if (vm.rawOptions.streamEnabled) {
        return getEtDateWithOffset(0);
      }

      return getEtDateWithOffset(-1);
    }

    function getEtDateWithOffset(offsetDays) {
      var parts = new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        year: "numeric",
        month: "2-digit",
        day: "2-digit"
      }).formatToParts(new Date());
      var map = {};
      var baseUtc;

      parts.forEach(function (part) {
        map[part.type] = part.value;
      });

      baseUtc = Date.UTC(
        Number(map.year || 1970),
        Number(map.month || 1) - 1,
        Number(map.day || 1)
      );

      return new Date(baseUtc + (Number(offsetDays || 0) * 86400000)).toISOString().slice(0, 10);
    }

    function buildSymbolsUrl() {
      var host = window.location.hostname || "localhost";
      var baseUrl = window.location.protocol === "file:" || window.location.port === "8081"
        ? (window.location.protocol + "//" + host + ":8080/api/v1/market/options-raw/symbols")
        : "/api/v1/market/options-raw/symbols";
      var params = new URLSearchParams();
      var mode = vm.rawOptions.streamEnabled ? "live" : "stop";

      if (vm.rawOptions.date) {
        params.set("date", vm.rawOptions.date);
      }
      params.set("mode", mode);

      return baseUrl + "?" + params.toString();
    }

    function buildRowsUrl(symbol) {
      var host = window.location.hostname || "localhost";
      var baseUrl = window.location.protocol === "file:" || window.location.port === "8081"
        ? (window.location.protocol + "//" + host + ":8080/api/v1/market/options-raw")
        : "/api/v1/market/options-raw";
      var params = new URLSearchParams();
      var mode = vm.rawOptions.streamEnabled ? "live" : "stop";

      params.set("symbol", symbol);
      params.set("limit", String(vm.rawOptions.limit || 120));
      if (vm.rawOptions.date) {
        params.set("date", vm.rawOptions.date);
      }
      params.set("mode", mode);

      return baseUrl + "?" + params.toString();
    }

    function ensureStream() {
      if (streamTimer) {
        window.clearInterval(streamTimer);
        streamTimer = null;
      }

      if (!vm.rawOptions.streamEnabled || vm.activePage !== "options-raw") {
        return;
      }

      streamTimer = window.setInterval(function () {
        if (vm.activePage !== "options-raw") {
          return;
        }
        vm.loadRawOptions(false);
      }, Math.max(2, Number(vm.rawOptions.streamSeconds || 6)) * 1000);
    }

    $scope.$watch(function () {
      return vm.activePage;
    }, function () {
      ensureStream();
    });

    $scope.$on("$destroy", function () {
      if (streamTimer) {
        window.clearInterval(streamTimer);
      }
    });
  };
})();
