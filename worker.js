import { onRequest as apiOnRequest } from "./functions/api/[[path]].js";

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/api" || path.startsWith("/api/")) {
      return apiOnRequest({ request, env, ctx });
    }

    // Serve KV/R2-backed signals on the static snapshot paths when present,
    // falling back to the committed web/signals.json asset on a miss.
    if (path.startsWith("/signals") && path.endsWith(".json")) {
      const known = {
        "/signals.json": "nse_equity",
        "/signals.nse_equity.json": "nse_equity",
        "/signals.us_equity.json": "us_equity",
        "/signals.nse_options.json": "nse_options",
        "/signals.us_options.json": "us_options",
      };
      const market = known[path] || url.searchParams.get("market") || "nse_equity";
      const apiUrl = new URL(`/api/signals?market=${encodeURIComponent(market)}`, url.origin);
      const apiRes = await apiOnRequest({ request: new Request(apiUrl, { method: "GET" }), env, ctx });
      if (apiRes.status !== 404 && apiRes.status !== 400) return apiRes;
    }

    return env.ASSETS.fetch(request);
  },
};
