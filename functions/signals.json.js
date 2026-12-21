export async function onRequest({ env }) {
  const key = "signals:nse_equity:latest";
  const kv = await env.SIGNALS_KV?.get(key, "json");
  if (kv) return new Response(JSON.stringify(kv), { headers: { "content-type": "application/json", "cache-control": "no-store" } });
  const r2 = await env.DATA_BUCKET?.get("signals/nse_equity/latest.json");
  if (r2) return new Response(await r2.text(), { headers: { "content-type": "application/json", "cache-control": "no-store" } });
  return new Response(JSON.stringify({ error: "No signals found" }), { status: 404, headers: { "content-type": "application/json" } });
}
