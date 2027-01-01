/**
 * CAN SLIM personal A-share market-data relay
 * Deploy as a Cloudflare Worker. This is a restricted data relay, not an open proxy.
 */
const ALLOWED_HOSTS = new Set([
  "qt.gtimg.cn",
  "web.ifzq.gtimg.cn",
  "smartbox.gtimg.cn",
  "push2.eastmoney.com",
  "d.10jqka.com.cn"
]);

function corsHeaders() {
  return {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400"
  };
}

function response(body, status = 200, extra = {}) {
  return new Response(body, {
    status,
    headers: { ...corsHeaders(), "X-Content-Type-Options": "nosniff", ...extra }
  });
}

function cacheSeconds(url) {
  // Live quotes and search results should be short-lived; historical K-lines can be cached longer.
  if (url.hostname === "qt.gtimg.cn" || url.hostname === "push2.eastmoney.com") return 10;
  if (url.hostname === "smartbox.gtimg.cn") return 60;
  if (url.pathname.includes("/appstock/app/fqkline/get")) return 3600;
  if (url.hostname === "d.10jqka.com.cn") return 15;
  return 10;
}

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") return response(null, 204);
    if (request.method !== "GET") return response("Method not allowed", 405);

    const incoming = new URL(request.url);
    const targetText = incoming.searchParams.get("url");
    if (!targetText) return response("Missing url parameter", 400);

    let target;
    try {
      target = new URL(targetText);
    } catch {
      return response("Invalid target URL", 400);
    }

    if (target.protocol !== "https:" || !ALLOWED_HOSTS.has(target.hostname)) {
      return response("Target host is not allowed", 403);
    }
    if (target.username || target.password || target.port) {
      return response("Credentials and custom ports are not allowed", 403);
    }

    const ttl = cacheSeconds(target);
    const cache = caches.default;
    const cacheKey = new Request(incoming.toString(), { method: "GET" });

    try {
      const cached = await cache.match(cacheKey);
      if (cached) {
        const headers = new Headers(cached.headers);
        for (const [k, v] of Object.entries(corsHeaders())) headers.set(k, v);
        headers.set("X-Worker-Cache", "HIT");
        return new Response(cached.body, { status: cached.status, headers });
      }

      const upstream = await fetch(target.toString(), {
        method: "GET",
        headers: {
          "Accept": request.headers.get("Accept") || "*/*",
          "User-Agent": "CAN-SLIM-Personal-Research/1.0"
        },
        redirect: "follow",
        signal: AbortSignal.timeout(12000),
        cf: { cacheTtl: ttl, cacheEverything: true }
      });

      if (!upstream.ok) {
        return response("Upstream returned HTTP " + upstream.status, 502, {
          "Content-Type": "text/plain; charset=utf-8",
          "Cache-Control": "no-store"
        });
      }

      const headers = new Headers(upstream.headers);
      for (const [k, v] of Object.entries(corsHeaders())) headers.set(k, v);
      headers.set("Cache-Control", "public, max-age=" + ttl);
      headers.set("X-Worker-Cache", "MISS");
      const result = new Response(upstream.body, { status: 200, headers });
      const stored = result.clone();
      await cache.put(cacheKey, stored);
      return result;
    } catch (error) {
      return response("Market data upstream error: " + (error?.message || "fetch failed"), 502, {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-store"
      });
    }
  }
};
