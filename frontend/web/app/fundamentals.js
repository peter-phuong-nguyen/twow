(function () {
  "use strict";

  window.registerFundamentalsPage = function registerFundamentalsPage(vm, $scope, deps) {
    var seriesChartInstance = null;
    var fundamentalsCache = {};

    vm.series = null;
    vm.change = { amount: 0, percent: 0 };
    vm.detailsSummary = null;
    vm.metricMode = "basic";
    vm.activeMetricGroups = { totalMetrics: 0, groups: [] };
    vm.newsItems = [];
    vm.ranges = [
      { label: "1D", timeframe: "1Min", limit: 120, days: 1 },
      { label: "1W", timeframe: "15Min", limit: 140, days: 7 },
      { label: "1M", timeframe: "1Hour", limit: 160, days: 30 },
      { label: "1Y", timeframe: "1Day", limit: 260, days: 365 }
    ];
    vm.activeRange = vm.ranges[0];
    vm.filters = {
      assetType: "stock",
      symbol: "AAPL",
      timeframe: vm.activeRange.timeframe,
      feed: "iex",
      limit: vm.activeRange.limit,
      start: null,
      end: ""
    };

    vm.applyRange = function applyRange(range) {
      vm.activeRange = range;
      vm.filters.timeframe = range.timeframe;
      vm.filters.limit = range.limit;
      vm.filters.start = null;
      vm.loadSeries();
    };

    vm.getLastClose = function getLastClose() {
      if (!vm.series || !vm.series.points.length) {
        return 0;
      }

      return vm.series.points[vm.series.points.length - 1].close;
    };

    vm.getCompanyName = function getCompanyName(symbol) {
      var names = {
        AAPL: "Apple Inc.",
        MSFT: "Microsoft Corporation",
        NVDA: "NVIDIA Corporation",
        TSLA: "Tesla, Inc.",
        META: "Meta Platforms, Inc."
      };

      return names[symbol] || symbol + " Corporation";
    };

    vm.setMetricMode = function setMetricMode(mode) {
      vm.metricMode = mode;
      syncDetailsForSymbol(vm.filters.symbol);
      loadFundamentals(vm.filters.symbol, mode);
    };

    vm.loadSeries = function loadSeries() {
      vm.loading = true;
      vm.errorMessage = "";

      fetch(buildSeriesUrl())
        .then(function (response) {
          return response.json().then(function (payload) {
            if (!response.ok) {
              throw new Error(payload.detail || "Request failed.");
            }

            return payload;
          });
        })
        .then(function (payload) {
          vm.series = payload;
          updateChange(payload);
          syncDetailsForSymbol(payload.symbol);
          loadFundamentals(payload.symbol, vm.metricMode);
          renderMarketChart(payload);
        })
        .catch(function (error) {
          vm.errorMessage = error.message;
        })
        .finally(function () {
          vm.loading = false;
          $scope.$applyAsync();
        });
    };

    vm._refreshFundamentalsChartTheme = function refreshFundamentalsChartTheme() {
      var axisColor = deps.getThemeVar("--chart-axis", "#8a9099");
      var gridColor = deps.getThemeVar("--chart-grid", "#f0eee8");
      var accentColor = deps.getThemeVar("--accent", "#39ae9b");

      if (!seriesChartInstance) {
        return;
      }

      seriesChartInstance.data.datasets[0].borderColor = accentColor;
      seriesChartInstance.data.datasets[0].backgroundColor = vm.theme === "dark" ? "rgba(88, 217, 188, 0.14)" : "rgba(57, 174, 155, 0.10)";
      seriesChartInstance.options.scales.x.ticks.color = axisColor;
      seriesChartInstance.options.scales.y.ticks.color = axisColor;
      seriesChartInstance.options.scales.y.grid.color = gridColor;
      seriesChartInstance.update();
    };

    function buildSeriesUrl() {
      var host = window.location.hostname || "localhost";
      var baseUrl = window.location.protocol === "file:" || window.location.port === "8081"
        ? (window.location.protocol + "//" + host + ":8080/api/v1/market/series")
        : "/api/v1/market/series";
      var params = new URLSearchParams();
      var rangeWindow = getRangeWindow();

      params.set("assetType", vm.filters.assetType);
      params.set("symbol", vm.filters.symbol);
      params.set("timeframe", vm.filters.timeframe);
      params.set("limit", String(vm.filters.limit));

      if (vm.filters.feed) {
        params.set("feed", vm.filters.feed);
      }
      if (vm.filters.start) {
        params.set("start", new Date(vm.filters.start).toISOString());
      } else if (rangeWindow.start) {
        params.set("start", rangeWindow.start);
      }
      if (vm.filters.end) {
        params.set("end", new Date(vm.filters.end).toISOString());
      } else if (rangeWindow.end) {
        params.set("end", rangeWindow.end);
      }

      return baseUrl + "?" + params.toString();
    }

    function buildFundamentalsUrl(symbol, mode) {
      var host = window.location.hostname || "localhost";
      var baseUrl = window.location.protocol === "file:" || window.location.port === "8081"
        ? (window.location.protocol + "//" + host + ":8080/api/v1/market/fundamentals")
        : "/api/v1/market/fundamentals";
      var params = new URLSearchParams();

      params.set("symbol", String(symbol || "").toUpperCase());
      params.set("mode", mode || "basic");
      if (vm.filters.feed) {
        params.set("feed", vm.filters.feed);
      }

      return baseUrl + "?" + params.toString();
    }

    function getFundamentalsCacheKey(symbol, mode) {
      return String(symbol || "").toUpperCase() + "::" + (mode || "basic");
    }

    function getRangeWindow() {
      var now = new Date();
      var start = new Date(now);
      var activeRange = vm.activeRange || vm.ranges[0];

      start.setUTCSeconds(0, 0);
      now.setUTCSeconds(0, 0);
      start.setUTCDate(start.getUTCDate() - (activeRange.days || 1));

      return {
        start: start.toISOString(),
        end: now.toISOString()
      };
    }

    function formatLabel(timestamp) {
      var date = new Date(timestamp);
      var activeRange = vm.activeRange ? vm.activeRange.label : "1D";

      if (activeRange === "1D") {
        return new Intl.DateTimeFormat("en-US", {
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
          timeZone: "UTC"
        }).format(date);
      }

      if (activeRange === "1W" || activeRange === "1M") {
        return new Intl.DateTimeFormat("en-US", {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
          timeZone: "UTC"
        }).format(date);
      }

      return new Intl.DateTimeFormat("en-US", {
        month: "short",
        day: "numeric",
        year: "2-digit",
        timeZone: "UTC"
      }).format(date);
    }

    function updateChange(series) {
      var points = series.points || [];
      var firstPoint;
      var lastPoint;

      if (!points.length) {
        vm.change = { amount: 0, percent: 0 };
        return;
      }

      firstPoint = points[0];
      lastPoint = points[points.length - 1];

      vm.change.amount = lastPoint.close - firstPoint.open;
      vm.change.percent = firstPoint.open ? (vm.change.amount / firstPoint.open) * 100 : 0;
    }

    function syncDetailsForSymbol(symbol) {
      var upperSymbol = (symbol || "").toUpperCase();
      var cacheKey = getFundamentalsCacheKey(upperSymbol, vm.metricMode);
      var fundamentals = fundamentalsCache[cacheKey];

      vm.detailsSummary = { totalMetrics: 0 };

      if (fundamentals) {
        vm.activeMetricGroups = fundamentals;
        vm.detailsSummary.totalMetrics = fundamentals.totalMetrics;
      } else {
        vm.activeMetricGroups = {
          totalMetrics: 0,
          groups: []
        };
      }

      vm.newsItems = getNewsItems(upperSymbol);
    }

    function loadFundamentals(symbol, mode) {
      var upperSymbol = String(symbol || "").toUpperCase();
      var metricMode = mode || vm.metricMode || "basic";
      var cacheKey = getFundamentalsCacheKey(upperSymbol, metricMode);

      if (!upperSymbol) {
        return;
      }

      if (fundamentalsCache[cacheKey]) {
        if (String(vm.filters.symbol || "").toUpperCase() === upperSymbol && vm.metricMode === metricMode) {
          syncDetailsForSymbol(upperSymbol);
          $scope.$applyAsync();
        }
        return;
      }

      fetch(buildFundamentalsUrl(upperSymbol, metricMode))
        .then(function (response) {
          return response.json().then(function (payload) {
            if (!response.ok) {
              throw new Error(payload.detail || "Unable to load fundamentals metrics.");
            }

            return payload;
          });
        })
        .then(function (payload) {
          fundamentalsCache[cacheKey] = mapFundamentalsPayload(payload);
          if (String(vm.filters.symbol || "").toUpperCase() === upperSymbol && vm.metricMode === metricMode) {
            syncDetailsForSymbol(upperSymbol);
          }
          $scope.$applyAsync();
        })
        .catch(function (_error) {
          if (String(vm.filters.symbol || "").toUpperCase() === upperSymbol && vm.metricMode === metricMode) {
            vm.errorMessage = "Unable to load fundamentals metrics.";
            $scope.$applyAsync();
          }
        });
    }

    function mapFundamentalsPayload(payload) {
      var groups = (payload && payload.groups) || [];

      return {
        totalMetrics: payload && typeof payload.total_metrics === "number" ? payload.total_metrics : 0,
        groups: groups.map(function (group) {
          return {
            title: group.title,
            tone: group.tone,
            items: (group.items || []).map(function (item) {
              return {
                label: item.label,
                value: item.value,
                trend: item.trend || null,
                diffText: item.diff_text || null
              };
            })
          };
        })
      };
    }

    function getNewsItems(symbol) {
      var newsBySymbol = {
        NVDA: [
          {
            symbol: "$NVDA",
            title: "CEO comments on open-source AI models and global chip strategy",
            image: "https://images.pexels.com/photos/7567443/pexels-photo-7567443.jpeg?auto=compress&cs=tinysrgb&w=1200",
            time: "Jul 22, 2026 at 6:58 AM"
          },
          {
            symbol: "$NVDA",
            title: "GB300 systems expand to U.S. production lines as demand accelerates",
            image: "https://images.pexels.com/photos/3183150/pexels-photo-3183150.jpeg?auto=compress&cs=tinysrgb&w=1200",
            time: "Jul 22, 2026 at 8:26 AM"
          }
        ],
        AAPL: [
          {
            symbol: "$AAPL",
            title: "Apple supplier network boosts next-cycle capacity ahead of launch window",
            image: "https://images.pexels.com/photos/1294886/pexels-photo-1294886.jpeg?auto=compress&cs=tinysrgb&w=1200",
            time: "Jul 22, 2026 at 7:24 AM"
          },
          {
            symbol: "$AAPL",
            title: "Services revenue outlook revised upward after strong retention metrics",
            image: "https://images.pexels.com/photos/3183197/pexels-photo-3183197.jpeg?auto=compress&cs=tinysrgb&w=1200",
            time: "Jul 22, 2026 at 9:11 AM"
          }
        ]
      };

      return newsBySymbol[symbol] || [
        {
          symbol: "$" + symbol,
          title: "Market participants monitor guidance and valuation metrics before earnings.",
          image: "https://images.pexels.com/photos/6801647/pexels-photo-6801647.jpeg?auto=compress&cs=tinysrgb&w=1200",
          time: "Updated today"
        }
      ];
    }

    function renderMarketChart(series) {
      var context = document.getElementById("seriesChart");
      var points = series.points || [];
      var accent = deps.getThemeVar("--accent", "#39ae9b");
      var axis = deps.getThemeVar("--chart-axis", "#8a9099");
      var grid = deps.getThemeVar("--chart-grid", "#f0eee8");
      var fill = vm.theme === "dark" ? "rgba(88, 217, 188, 0.14)" : "rgba(57, 174, 155, 0.10)";

      if (!context) {
        return;
      }

      if (seriesChartInstance) {
        seriesChartInstance.destroy();
      }

      seriesChartInstance = new Chart(context, {
        type: "line",
        data: {
          labels: points.map(function (point) {
            return formatLabel(point.time);
          }),
          datasets: [
            {
              label: series.symbol + " close",
              data: points.map(function (point) {
                return point.close;
              }),
              borderColor: accent,
              backgroundColor: fill,
              pointRadius: 0,
              borderWidth: 2.25,
              fill: true,
              tension: 0.22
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
            }
          },
          scales: {
            x: {
              ticks: {
                color: axis,
                maxTicksLimit: 9,
                maxRotation: 0
              },
              grid: {
                display: false
              },
              border: {
                display: false
              }
            },
            y: {
              position: "right",
              ticks: {
                color: axis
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
