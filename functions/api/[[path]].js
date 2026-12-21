const JSON_HEADERS = { "content-type": "application/json", "cache-control": "no-store" };
const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: JSON_HEADERS });
const text = (body, status = 200) => new Response(body, { status });

async function readJson(request) {
  try { return await request.json(); } catch { return {}; }
}

async function getSignals(env, market) {
  const key = `signals:${market}:latest`;
  const kv = await env.SIGNALS_KV?.get(key, "json");
  if (kv) return kv;
  const r2 = await env.DATA_BUCKET?.get(`signals/${market}/latest.json`);
  if (r2) return await r2.json();
  return null;
}

async function putSignals(env, market, signals) {
  const body = JSON.stringify(signals);
  await env.SIGNALS_KV?.put(`signals:${market}:latest`, body, { expirationTtl: 86400 * 7 });
  await env.DATA_BUCKET?.put(`signals/${market}/latest.json`, body, {
    httpMetadata: { contentType: "application/json" },
  });
  const day = new Date().toISOString().slice(0, 10);
  await env.DATA_BUCKET?.put(`signals/${market}/${day}.json`, body, {
    httpMetadata: { contentType: "application/json" },
  });
}

async function handleSignals(request, env) {
  const url = new URL(request.url);
  const market = url.searchParams.get("market") || "nse_equity";
  if (request.method === "POST") {
    const signals = await readJson(request);
    if (!signals?.days) return json({ error: "invalid signals payload" }, 400);
    await putSignals(env, market, signals);
    return json({ ok: true, market });
  }
  const signals = await getSignals(env, market);
  if (!signals) return json({ error: "No signals found", market }, 404);
  return json(signals);
}

async function handleDecide(request, env) {
  const body = await readJson(request);
  const decision = {
    ...body,
    decided_at: new Date().toISOString(),
    id: crypto.randomUUID(),
  };
  await env.SIGNALS_KV?.put(`decision:${decision.id}`, JSON.stringify(decision), { expirationTtl: 86400 * 30 });
  const day = new Date().toISOString().slice(0, 10);
  const key = `decisions:${day}`;
  const existing = (await env.SIGNALS_KV?.get(key, "json")) || [];
  existing.push(decision);
  await env.SIGNALS_KV?.put(key, JSON.stringify(existing), { expirationTtl: 86400 * 30 });
  return json({ ok: true, id: decision.id });
}

async function handleFyersAuth(url, env) {
  const appId = env.FYERS_APP_ID;
  const redirectUri = `${url.origin}/api/fyers/callback`;
  const state = crypto.randomUUID();
  await env.SIGNALS_KV?.put(`fyers:state:${state}`, "pending", { expirationTtl: 600 });
  const authUrl = `https://api-t1.fyers.in/api/v3/generate-authcode?client_id=${encodeURIComponent(appId)}&redirect_uri=${encodeURIComponent(redirectUri)}&response_type=code&state=${encodeURIComponent(state)}`;
  return Response.redirect(authUrl, 302);
}

async function handleFyersCallback(url, env) {
  const code = url.searchParams.get("auth_code") || url.searchParams.get("code");
  const state = url.searchParams.get("state");
  const s = url.searchParams.get("s");
  if (s !== "ok" || !code) return text(`Fyers login failed: ${url.searchParams.get("message") || "missing auth_code"}`, 400);
  if (state) {
    const pending = await env.SIGNALS_KV?.get(`fyers:state:${state}`);
    if (!pending) return text("Invalid/expired state", 400);
    await env.SIGNALS_KV?.delete(`fyers:state:${state}`);
  }
  const tokenRes = await fetch("https://api-t1.fyers.in/api/v3/validate-authcode", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      grant_type: "authorization_code",
      appIdHash: await sha256(`${env.FYERS_APP_ID}:${env.FYERS_SECRET}`),
      code,
    }),
  });
  const tokenData = await tokenRes.json();
  if (tokenData.s !== "ok") return text(`Token exchange failed: ${JSON.stringify(tokenData)}`, 400);
  await env.SIGNALS_KV?.put("fyers:access_token", tokenData.access_token, { expirationTtl: 86400 });
  await env.SIGNALS_KV?.put("fyers:token_meta", JSON.stringify({
    updated_at: new Date().toISOString(),
    expires_hint: "end_of_day",
  }), { expirationTtl: 86400 });
  return new Response(loginSuccessHtml(), { headers: { "content-type": "text/html; charset=utf-8" } });
}

async function handleFyersStatus(env) {
  const meta = await env.SIGNALS_KV?.get("fyers:token_meta", "json");
  const hasToken = !!(await env.SIGNALS_KV?.get("fyers:access_token"));
  return json({ connected: hasToken, ...meta });
}

async function handleTrigger(request, env) {
  const body = await readJson(request);
  const market = body.market || "both";
  const slot = body.slot || "plan";
  const ghRes = await fetch(
    `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/fno-daily.yml/dispatches`,
    {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GITHUB_TOKEN}`,
        accept: "application/vnd.github+json",
        "content-type": "application/json",
        "user-agent": "fno-orchestrator",
      },
      body: JSON.stringify({ ref: "main", inputs: { market, slot } }),
    }
  );
  if (ghRes.status === 204) return json({ ok: true, market, slot });
  return json({ ok: false, status: ghRes.status, detail: await ghRes.text() }, 500);
}

async function handleAnalyze(request, env) {
  const body = await readJson(request);
  const { market = "nse_equity", question = "Analyze current setup" } = body;
  const signals = await getSignals(env, market);
  if (!signals) return json({ error: "No signals available" }, 404);
  const prompt = `You are a conservative intraday trading assistant. Analyze this signal JSON and answer the user question.\nRules: no hype, no guarantees, mention risk, respect no-trade.\n\nQuestion: ${question}\n\nSignals JSON:\n${JSON.stringify(signals).slice(0, 12000)}`;
  const r = await fetch("https://openrouter.ai/api/v1/chat/completions", {
    method: "POST",
    headers: {
      authorization: `Bearer ${env.OPENROUTER_API_KEY}`,
      "content-type": "application/json",
      "http-referer": "https://fno.vayalabs.in",
      "x-title": "fno-signals",
    },
    body: JSON.stringify({
      model: body.model || "meta-llama/llama-3.1-8b-instruct:free",
      messages: [{ role: "user", content: prompt }],
      max_tokens: 500,
    }),
  });
  const data = await r.json();
  const answer = data?.choices?.[0]?.message?.content || data?.error?.message || "No response";
  return json({ ok: true, answer, model: data?.model || null });
}

async function handleTelegram(request, env) {
  if (request.method !== "POST") return text("OK");
  const update = await readJson(request);
  const msg = update.message || update.callback_query?.message;
  const chatId = msg?.chat?.id;
  const textMsg = (update.message?.text || update.callback_query?.data || "").trim();
  const fromId = String(update.message?.from?.id || update.callback_query?.from?.id || "");
  const allowed = (env.AUTHORIZED_USERS || "").split(",").map((s) => s.trim()).filter(Boolean);
  if (!chatId) return json({ ok: true });
  if (allowed.length && !allowed.includes(fromId)) {
    await tgSend(env, chatId, "Unauthorized.");
    return json({ ok: true });
  }

  const [cmd, ...rest] = textMsg.split(/\s+/);
  const arg = rest.join(" ").trim();
  if (cmd === "/start" || cmd === "/help") {
    await tgSend(env, chatId, "fno bot\n/login - Fyers login\n/status - Fyers status\n/signals [nse_equity|us_equity]\n/trigger [market] [slot]\n/analyze [market] [question]");
  } else if (cmd === "/login") {
    const url = new URL(request.url);
    await tgSend(env, chatId, `Login: ${url.origin}/api/fyers/auth`);
  } else if (cmd === "/status") {
    const meta = await env.SIGNALS_KV?.get("fyers:token_meta", "json");
    const hasToken = !!(await env.SIGNALS_KV?.get("fyers:access_token"));
    await tgSend(env, chatId, hasToken ? `Fyers connected. Updated: ${meta?.updated_at || "unknown"}` : "Fyers not connected. Use /login");
  } else if (cmd === "/signals") {
    const market = arg || "nse_equity";
    const signals = await getSignals(env, market);
    if (!signals) await tgSend(env, chatId, `No signals for ${market}`);
    else {
      const u = signals?.days?.[0]?.updates?.slice(-1)?.[0] || {};
      const reasons = (u.reasons || []).join(", ") || "—";
      await tgSend(env, chatId, `${market}\nDecision: ${u.label || u.decision || "unknown"}\nInstrument: ${signals.instrument || "-"}\nReason: ${reasons}\nUpdated: ${signals.generated_at || "-"}`);
    }
  } else if (cmd === "/trigger") {
    const [market = "both", slot = "plan"] = arg.split(/\s+/);
    const ghRes = await fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/fno-daily.yml/dispatches`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GITHUB_TOKEN}`,
        accept: "application/vnd.github+json",
        "content-type": "application/json",
        "user-agent": "fno-orchestrator",
      },
      body: JSON.stringify({ ref: "main", inputs: { market, slot } }),
    });
    await tgSend(env, chatId, ghRes.status === 204 ? `Triggered ${market}/${slot}` : `Trigger failed: ${ghRes.status}`);
  } else if (cmd === "/analyze") {
    const parts = arg.split(/\s+/);
    const market = (parts[0] === "us_equity" || parts[0] === "nse_equity") ? parts.shift() : "nse_equity";
    const question = parts.join(" ") || "Analyze current setup and key risk.";
    const signals = await getSignals(env, market);
    if (!signals) { await tgSend(env, chatId, `No signals for ${market}`); return json({ ok: true }); }
    const prompt = `You are a conservative intraday trading assistant. Analyze this signal JSON and answer.\nNo hype. Mention risk. Respect no-trade.\n\nQuestion: ${question}\n\nSignals:\n${JSON.stringify(signals).slice(0, 8000)}`;
    const r = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: { authorization: `Bearer ${env.OPENROUTER_API_KEY}`, "content-type": "application/json" },
      body: JSON.stringify({ model: "meta-llama/llama-3.1-8b-instruct:free", messages: [{ role: "user", content: prompt }], max_tokens: 400 }),
    });
    const data = await r.json();
    const answer = data?.choices?.[0]?.message?.content || data?.error?.message || "No response";
    await tgSend(env, chatId, answer.slice(0, 4000));
  } else {
    await tgSend(env, chatId, "Unknown command. /help");
  }
  return json({ ok: true });
}

async function tgSend(env, chatId, textMsg) {
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text: textMsg }),
  });
}

async function sha256(s) {
  const data = new TextEncoder().encode(s);
  const hash = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(hash)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function loginSuccessHtml() {
  return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Fyers Connected</title>
<style>body{font-family:system-ui;margin:40px;line-height:1.5;background:#0b0f14;color:#e6edf3} .card{max-width:520px;margin:auto;padding:24px;border:1px solid #30363d;border-radius:12px;background:#161b22} a{color:#7ee787}</style></head>
<body><div class="card"><h2>✅ Fyers connected</h2><p>Access token stored for today. You can close this window.</p><p><a href="/">Back to dashboard</a></p></div></body></html>`;
}

export async function onRequest(context) {
  const { request, env } = context;
  const url = new URL(request.url);
  const path = url.pathname;
  try {
    if (path === "/api/signals") return await handleSignals(request, env);
    if (path === "/api/decide") return await handleDecide(request, env);
    if (path === "/api/fyers/auth") return await handleFyersAuth(url, env);
    if (path === "/api/fyers/callback") return await handleFyersCallback(url, env);
    if (path === "/api/fyers/status") return await handleFyersStatus(env);
    if (path === "/api/trigger") return await handleTrigger(request, env);
    if (path === "/api/analyze") return await handleAnalyze(request, env);
    if (path === "/api/telegram") return await handleTelegram(request, env);
    if (path === "/api/health") return json({ ok: true, service: "fno-pages", ts: new Date().toISOString() });
    return json({ error: "not found", path }, 404);
  } catch (err) {
    return json({ error: String(err?.message || err) }, 500);
  }
}
