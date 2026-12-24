// Backend base URL. Override before app.js loads, or with ?api=http://host:port in the page URL.
(function () {
  var fromQuery = new URLSearchParams(window.location.search).get("api");
  var staticPorts = { "4173": true, "5173": true, "3000": true };
  var sameOrigin = !staticPorts[window.location.port];
  var localApi = window.location.protocol + "//" + window.location.hostname + ":8000";
  window.SLEIGH_API_BASE = fromQuery || window.SLEIGH_API_BASE || (sameOrigin ? window.location.origin : localApi);
})();
