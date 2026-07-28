(function () {
  "use strict";

  angular
    .module("marketDashboardApp", ["ngRoute"])
    .config(configureRoutes)
    .controller("DashboardController", DashboardController);

  configureRoutes.$inject = ["$routeProvider", "$locationProvider"];
  DashboardController.$inject = ["$scope", "$location"];

  function configureRoutes($routeProvider, $locationProvider) {
    $routeProvider
      .when("/gex", {
        templateUrl: "gex-page.html"
      })
      .when("/fundamentals", {
        templateUrl: "fundamentals-page.html"
      })
      .when("/options-raw", {
        templateUrl: "options-raw-page.html"
      })
      .otherwise({
        redirectTo: "/gex"
      });

    $locationProvider.hashPrefix("!");
  }

  function DashboardController($scope, $location) {
    var vm = this;
    var THEME_STORAGE_KEY = "marketDashboardTheme";

    vm.loading = false;
    vm.errorMessage = "";
    vm.activePage = "gex";
    vm.theme = getPreferredTheme();

    vm.goToPage = function goToPage(page) {
      var normalized = "gex";

      if (page === "fundamentals") {
        normalized = "fundamentals";
      }
      if (page === "options-raw") {
        normalized = "options-raw";
      }

      if (vm.activePage === normalized) {
        return;
      }

      vm.activePage = normalized;
      $location.path("/" + normalized);
    };

    vm.isPage = function isPage(page) {
      return vm.activePage === page;
    };

    vm.loadCurrentView = function loadCurrentView() {
      if (vm.activePage === "gex") {
        if (typeof vm.loadOptionsFlow === "function") {
          vm.loadOptionsFlow();
        }
        return;
      }

      if (vm.activePage === "options-raw") {
        if (typeof vm.loadRawOptions === "function") {
          vm.loadRawOptions();
        }
        return;
      }

      if (typeof vm.loadSeries === "function") {
        vm.loadSeries();
      }
    };

    vm.setTheme = function setTheme(mode) {
      vm.theme = mode === "dark" ? "dark" : "light";
      applyTheme(vm.theme);
      refreshChartTheme();

      try {
        window.localStorage.setItem(THEME_STORAGE_KEY, vm.theme);
      } catch (_error) {
        // Ignore storage failures and keep in-memory theme.
      }
    };

    $scope.$on("$routeChangeSuccess", function () {
      syncPageFromRoute();
      $scope.$applyAsync();

      window.setTimeout(function () {
        vm.loadCurrentView();
      }, 0);
    });

    function getPreferredTheme() {
      var saved;

      try {
        saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      } catch (_error) {
        saved = null;
      }

      if (saved === "dark" || saved === "light") {
        return saved;
      }

      if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
        return "dark";
      }

      return "dark";
    }

    function syncPageFromRoute() {
      var path = $location.path();

      if (path === "/fundamentals") {
        vm.activePage = "fundamentals";
        return;
      }

      if (path === "/options-raw") {
        vm.activePage = "options-raw";
        return;
      }

      vm.activePage = "gex";
    }

    function applyTheme(theme) {
      document.documentElement.setAttribute("data-theme", theme === "dark" ? "dark" : "light");
    }

    function getThemeVar(name, fallback) {
      var value = window.getComputedStyle(document.documentElement).getPropertyValue(name);
      return value ? value.trim() : fallback;
    }

    function refreshChartTheme() {
      if (typeof vm._refreshFundamentalsChartTheme === "function") {
        vm._refreshFundamentalsChartTheme();
      }

      if (typeof vm._refreshGexChartTheme === "function") {
        vm._refreshGexChartTheme();
      }
    }

    if (typeof window.registerFundamentalsPage === "function") {
      window.registerFundamentalsPage(vm, $scope, {
        getThemeVar: getThemeVar
      });
    }

    if (typeof window.registerGexPage === "function") {
      window.registerGexPage(vm, $scope, {
        getThemeVar: getThemeVar
      });
    }

    if (typeof window.registerRawOptionsPage === "function") {
      window.registerRawOptionsPage(vm, $scope);
    }

    applyTheme(vm.theme);
    syncPageFromRoute();
    vm.loadCurrentView();
  }
})();
