// Backend base URL. Override before app.js loads, or with ?api=http://host:port in the page URL.
(function () {
  var fromQuery = new URLSearchParams(window.location.search).get("api");
  window.SLEIGH_API_BASE = fromQuery || window.SLEIGH_API_BASE || "http://localhost:8000";
})();
