(function () {
  "use strict";

  window.registerGexPage = function registerGexPage(vm, $scope, deps) {
    var optionsChartInstance = null;
    var optionsFlowCache = {};

    vm.optionsFlow = {
      loading: false,
      errorMessage: "",
      symbol: "",
      underlyingPrice: 0,
      summary: {
        totalTrades: 0,
        blockTrades: 0,
        sweepTrades: 0,
        totalNotional: 0,
        bullishNotional: 0,
        bearishNotional: 0,
        callNotional: 0,
        putNotional: 0
      },
      items: [],
      chartPoints: []
    };

    vm.flowFilters = {
      window: "1D",
      expiration: "all",
      premium: "100k",
      flowType: "all"
    };

    vm.flowWindows = ["1D", "1W", "1M"];
    vm.expirationFilters = [
      { label: "All", value: "all" },
      { label: "0 DTE", value: "0dte" },
      { label: "Short", value: "short" },
      { label: "Long", value: "long" }
    ];
    vm.premiumFilters = [
      { label: "$100K+", value: "100k" },
      { label: "$500K+", value: "500k" },
      { label: "$1M+", value: "1m" }
    ];
    vm.flowTypeFilters = [
      { label: "All Flow", value: "all" },
      { label: "Blocks", value: "block" },
      { label: "Sweeps", value: "sweep" }
    ];

    vm.setFlowWindow = function setFlowWindow(windowKey) {
      vm.flowFilters.window = windowKey;
      vm.loadOptionsFlow();
    };

    vm.setFlowExpiration = function setFlowExpiration(expiration) {
      vm.flowFilters.expiration = expiration;
      vm.loadOptionsFlow();
    };

    vm.setFlowPremium = function setFlowPremium(premium) {
      vm.flowFilters.premium = premium;
      vm.loadOptionsFlow();
    };

    vm.setFlowType = function setFlowType(flowType) {
      vm.flowFilters.flowType = flowType;
      vm.loadOptionsFlow();
    };

    vm.loadOptionsFlow = function loadOptionsFlow() {
      var upperSymbol = String(vm.filters && vm.filters.symbol || "").toUpperCase();
      var cacheKey = getOptionsFlowCacheKey(upperSymbol, vm.flowFilters);

      if (!upperSymbol) {
        return;
      }

      vm.loading = true;

      if (optionsFlowCache[cacheKey]) {
        vm.optionsFlow = optionsFlowCache[cacheKey];
        if (vm.activePage === "gex") {
          renderOptionsFlowChart(vm.optionsFlow);
        }
        vm.optionsFlow.loading = false;
        vm.loading = false;
        $scope.$applyAsync();
        return;
      }

      vm.optionsFlow.loading = true;
      vm.optionsFlow.errorMessage = "";

      fetch(buildOptionsFlowUrl(upperSymbol))
        .then(function (response) {
          return response.json().then(function (payload) {
            if (!response.ok) {
              throw new Error(payload.detail || "Unable to load options flow.");
            }

            return payload;
          });
        })
        .then(function (payload) {
          vm.optionsFlow = mapOptionsFlowPayload(payload);
          optionsFlowCache[cacheKey] = vm.optionsFlow;

          if (vm.activePage === "gex") {
            renderOptionsFlowChart(vm.optionsFlow);
          }

          $scope.$applyAsync();
        })
        .catch(function (error) {
          vm.optionsFlow.errorMessage = error.message || "Unable to load options flow.";
          $scope.$applyAsync();
        })
        .finally(function () {
          vm.optionsFlow.loading = false;
          vm.loading = false;
          $scope.$applyAsync();
        });
    };

    vm._refreshGexChartTheme = function refreshGexChartTheme() {
      var axisColor = deps.getThemeVar("--chart-axis", "#8a9099");
      var gridColor = deps.getThemeVar("--chart-grid", "#f0eee8");

      if (!optionsChartInstance) {
        return;
      }

      optionsChartInstance.options.scales.x.ticks.color = axisColor;
      optionsChartInstance.options.scales.y.ticks.color = axisColor;
      optionsChartInstance.options.scales.y.grid.color = gridColor;
      optionsChartInstance.update();
    };

    function buildOptionsFlowUrl(symbol) {
      var host = window.location.hostname || "localhost";
      var baseUrl = window.location.protocol === "file:" || window.location.port === "8081"
        ? (window.location.protocol + "//" + host + ":8080/api/v1/market/options-flow")
        : "/api/v1/market/options-flow";
      var params = new URLSearchParams();

      params.set("symbol", String(symbol || "").toUpperCase());
      params.set("window", vm.flowFilters.window || "1D");
      params.set("expirationFilter", vm.flowFilters.expiration || "all");
      params.set("premiumFilter", vm.flowFilters.premium || "100k");
      params.set("flowFilter", vm.flowFilters.flowType || "all");

      if (vm.filters && vm.filters.feed) {
        params.set("feed", vm.filters.feed);
      }

      return baseUrl + "?" + params.toString();
    }

    function getOptionsFlowCacheKey(symbol, filters) {
      return [
        String(symbol || "").toUpperCase(),
        filters.window || "1D",
        filters.expiration || "all",
        filters.premium || "100k",
        filters.flowType || "all"
      ].join("::");
    }

    function mapOptionsFlowPayload(payload) {
      return {
        symbol: payload && payload.symbol ? payload.symbol : "",
        underlyingPrice: payload && typeof payload.underlying_price === "number" ? payload.underlying_price : 0,
        window: payload && payload.window ? payload.window : "1D",
        expirationFilter: payload && payload.expiration_filter ? payload.expiration_filter : "all",
        premiumFilter: payload && payload.premium_filter ? payload.premium_filter : "100k",
        flowFilter: payload && payload.flow_filter ? payload.flow_filter : "all",
        updatedAt: payload && payload.updated_at ? payload.updated_at : "",
        summary: {
          totalTrades: payload && payload.summary ? payload.summary.total_trades || 0 : 0,
          blockTrades: payload && payload.summary ? payload.summary.block_trades || 0 : 0,
          sweepTrades: payload && payload.summary ? payload.summary.sweep_trades || 0 : 0,
          totalNotional: payload && payload.summary ? payload.summary.total_notional || 0 : 0,
          bullishNotional: payload && payload.summary ? payload.summary.bullish_notional || 0 : 0,
          bearishNotional: payload && payload.summary ? payload.summary.bearish_notional || 0 : 0,
          callNotional: payload && payload.summary ? payload.summary.call_notional || 0 : 0,
          putNotional: payload && payload.summary ? payload.summary.put_notional || 0 : 0
        },
        items: (payload && payload.items ? payload.items : []).map(function (item) {
          return {
            time: item.time,
            contract: item.contract,
            side: item.side,
            tradeType: item.trade_type,
            aggression: item.aggression,
            expiration: item.expiration,
            dte: item.dte,
            strike: item.strike,
            premium: item.premium,
            premiumText: item.premium_text,
            notional: item.notional,
            notionalText: item.notional_text,
            size: item.size,
            price: item.price,
            bid: item.bid,
            ask: item.ask,
            spot: item.spot,
            sentiment: item.sentiment,
            premiumBucket: item.premium_bucket
          };
        }).reverse(),
        chartPoints: (payload && payload.chart_points ? payload.chart_points : []).map(function (point) {
          return {
            time: point.time,
            notional: point.notional,
            blockNotional: point.block_notional,
            sweepNotional: point.sweep_notional
          };
        })
      };
    }

    function renderOptionsFlowChart(flow) {
      var context = document.getElementById("flowChart");
      var points = flow.chartPoints || [];
      var positive = "#32e679";
      var negative = "#ff4d60";
      var neutral = "#f5f5f1";
      var axis = deps.getThemeVar("--chart-axis", "#8a9099");
      var grid = deps.getThemeVar("--chart-grid", "#f0eee8");

      if (!context) {
        return;
      }

      if (optionsChartInstance) {
        optionsChartInstance.destroy();
      }

      optionsChartInstance = new Chart(context, {
        type: "line",
        data: {
          labels: points.map(function (point) {
            return point.time;
          }),
          datasets: [
            {
              label: (flow.symbol || "") + " block notional",
              data: points.map(function (point) {
                return point.blockNotional;
              }),
              borderColor: positive,
              backgroundColor: "rgba(50, 230, 121, 0.08)",
              pointRadius: 0,
              borderWidth: 2,
              tension: 0.22,
              fill: false
            },
            {
              label: (flow.symbol || "") + " sweep notional",
              data: points.map(function (point) {
                return point.sweepNotional;
              }),
              borderColor: negative,
              backgroundColor: "rgba(255, 77, 96, 0.08)",
              pointRadius: 0,
              borderWidth: 2,
              tension: 0.22,
              fill: false
            },
            {
              label: (flow.symbol || "") + " total notional",
              data: points.map(function (point) {
                return point.notional;
              }),
              borderColor: neutral,
              backgroundColor: "rgba(255, 255, 255, 0.05)",
              pointRadius: 0,
              borderWidth: 1.8,
              tension: 0.14,
              fill: false
            }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: {
            duration: 450
          },
          plugins: {
            legend: {
              display: false
            },
            tooltip: {
              callbacks: {
                label: function (context) {
                  return "Notional $" + Number(context.raw || 0).toLocaleString();
                }
              }
            }
          },
          scales: {
            x: {
              ticks: {
                color: axis,
                maxRotation: 0,
                maxTicksLimit: 8,
                autoSkip: true
              },
              grid: {
                color: "rgba(255, 255, 255, 0.05)"
              },
              border: {
                display: false
              }
            },
            y: {
              position: "right",
              ticks: {
                color: axis,
                callback: function (value) {
                  return "$" + Number(value).toLocaleString();
                }
              },
              grid: {
                color: grid
              },
              border: {
                display: false
              }
            }
          }
        }
      });
    }
  };
})();
