import { onRequest as liveOnRequest } from "./live.js";

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};
const TEXT_HEADERS = {
  "content-type": "text/plain; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};
const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: JSON_HEADERS });
const text = (body, status = 200) => new Response(body, { status, headers: TEXT_HEADERS });

const MARKETS = ["nse_equity", "us_equity", "nse_options", "us_options"];
const TRIGGER_MARKETS = ["nse_equity", "us_equity", "both"];
const SLOTS = ["plan", "check", "close"];

async function readJson(request) {
  try { return await request.json(); } catch { return {}; }
}

async function sha256(s) {
  const data = new TextEncoder().encode(s);
  const hash = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(hash)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || !a || !b) return false;
  const enc = new TextEncoder();
  const [ha, hb] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(a)),
    crypto.subtle.digest("SHA-256", enc.encode(b)),
  ]);
  const ba = new Uint8Array(ha), bb = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < ba.length; i++) diff |= ba[i] ^ bb[i];
  return diff === 0;
}

async function ingestAuthed(request, env) {
  return safeEqual(request.headers.get("X-Ingest-Key") || "", env.INGEST_SECRET || "");
}

function normalizeMarket(value) {
  const v = String(value || "").trim().toLowerCase();
  if (v === "nse" || v === "nse_equity") return "nse_equity";
  if (v === "us" || v === "us_equity") return "us_equity";
  return null;
}

async function getSignals(env, market) {
  if (env.SIGNALS_KV) {
    const kv = await env.SIGNALS_KV.get(`signals:${market}:latest`, "json").catch(() => null);
    if (kv) return kv;
  }
  if (env.DATA_BUCKET) {
    const r2 = await env.DATA_BUCKET.get(`signals/${market}/latest.json`).catch(() => null);
    if (r2) return await r2.json();
  }
  return null;
}

async function putSignals(env, market, incoming) {
  let days = incoming.days;
  const prev = await getSignals(env, market).catch(() => null);
  if (prev && Array.isArray(prev.days)) {
    const prevByDate = new Map(prev.days.map((d) => [d?.date, d]));
    days = incoming.days.map((d) => {
      const old = prevByDate.get(d?.date);
      if (!old || !Array.isArray(old.updates)) return d;
      const bySlot = new Map(old.updates.map((u) => [u?.slot, u]));
      for (const u of d.updates || []) bySlot.set(u?.slot, u);
      const updates = [...bySlot.values()].sort((a, b) => String(a?.slot).localeCompare(String(b?.slot)));
      return { ...d, updates };
    });
  }
  const merged = { ...incoming, days };
  const body = JSON.stringify(merged);
  if (env.SIGNALS_KV) {
    await env.SIGNALS_KV.put(`signals:${market}:latest`, body, { expirationTtl: 86400 * 7 });
  }
  if (env.DATA_BUCKET) {
    const day = days?.[0]?.date || new Date().toISOString().slice(0, 10);
    await env.DATA_BUCKET.put(`signals/${market}/latest.json`, body, {
      httpMetadata: { contentType: "application/json" },
    });
    await env.DATA_BUCKET.put(`signals/${market}/${day}.json`, body, {
      httpMetadata: { contentType: "application/json" },
    });
  }
}

async function handleSignals(request, env) {
  const url = new URL(request.url);
  const market = url.searchParams.get("market") || "nse_equity";
  if (!MARKETS.includes(market)) return json({ error: "invalid market", allowed: MARKETS }, 400);
  if (request.method === "POST") {
    if (!(await ingestAuthed(request, env))) return json({ error: "unauthorized" }, 401);
    const signals = await readJson(request);
    if (!signals || Array.isArray(signals) || !Array.isArray(signals.days) || !signals.days.length) {
      return json({ error: "invalid signals payload: non-empty days[] required" }, 400);
    }
    await putSignals(env, market, signals);
    return json({ ok: true, market });
  }
  if (request.method !== "GET" && request.method !== "HEAD") return json({ error: "method not allowed" }, 405);
  const signals = await getSignals(env, market);
  if (!signals) return json({ error: "No signals found", market }, 404);
  return json(signals);
}

async function handleDecide(request, env) {
  if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
  if (!(await ingestAuthed(request, env))) return json({ error: "unauthorized" }, 401);
  const body = await readJson(request);
  if (!body || typeof body !== "object" || Array.isArray(body)) return json({ error: "invalid body" }, 400);
  const raw = JSON.stringify(body);
  if (raw.length > 32768) return json({ error: "body too large" }, 413);
  const decision = { ...body, decided_at: new Date().toISOString(), id: crypto.randomUUID() };
  const day = new Date().toISOString().slice(0, 10);
  const key = `decisions:${day}`;
  const existingRaw = (await env.SIGNALS_KV?.get(key, "json").catch(() => null)) || [];
  const existing = (Array.isArray(existingRaw) ? existingRaw : []).slice(-199);
  existing.push(decision);
  if (env.SIGNALS_KV) {
    await env.SIGNALS_KV.put(`decision:${decision.id}`, JSON.stringify(decision), { expirationTtl: 86400 * 30 });
    await env.SIGNALS_KV.put(key, JSON.stringify(existing), { expirationTtl: 86400 * 30 });
  }
  return json({ ok: true, id: decision.id });
}

async function handleFyersAuth(url, request, env) {
  if (!env.FYERS_APP_ID) return text("FYERS_APP_ID is not configured on the Worker.", 503);
  if (!env.SIGNALS_KV) return text("SIGNALS_KV binding is missing.", 503);
  let ok = await ingestAuthed(request, env);
  const nonce = url.searchParams.get("t") || "";
  if (!ok && nonce) {
    const k = `fyers:login:${nonce}`;
    const hit = await env.SIGNALS_KV.get(k);
    if (hit) {
      await env.SIGNALS_KV.delete(k);
      ok = true;
    }
  }
  if (!ok) return text("Forbidden: start from Telegram /login for a one-time link.", 403);

  const redirectUri = `${url.origin}/api/fyers/callback`;
  const state = crypto.randomUUID();
  await env.SIGNALS_KV.put(`fyers:state:${state}`, "pending", { expirationTtl: 600 });
  const authUrl = `https://api-t1.fyers.in/api/v3/generate-authcode?client_id=${encodeURIComponent(env.FYERS_APP_ID)}&redirect_uri=${encodeURIComponent(redirectUri)}&response_type=code&state=${encodeURIComponent(state)}`;
  return new Response(null, { status: 302, headers: { location: authUrl, "cache-control": "no-store" } });
}

async function handleFyersCallback(url, env) {
  const code = url.searchParams.get("auth_code") || url.searchParams.get("code");
  const state = url.searchParams.get("state") || "";
  const s = url.searchParams.get("s");
  if (s !== "ok" || !code) return text(`Login failed: ${url.searchParams.get("message") || "missing auth_code"}`, 400);
  if (!state || !env.SIGNALS_KV) return text("Missing state or KV binding", 400);
  if (!env.FYERS_APP_ID || !env.FYERS_SECRET) return text("FYERS_APP_ID / FYERS_SECRET not configured", 503);

  const stateKey = `fyers:state:${state}`;
  const pending = await env.SIGNALS_KV.get(stateKey);
  if (!pending) return text("Invalid or expired state. Start again from Telegram /login.", 400);
  await env.SIGNALS_KV.delete(stateKey);

  const tokenRes = await fetch("https://api-t1.fyers.in/api/v3/validate-authcode", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      grant_type: "authorization_code",
      appIdHash: await sha256(`${env.FYERS_APP_ID}:${env.FYERS_SECRET}`),
      code,
    }),
  });
  const tokenData = await tokenRes.json().catch(() => ({}));
  if (!tokenRes.ok || tokenData?.s !== "ok" || typeof tokenData?.access_token !== "string" || !tokenData.access_token) {
    return text(`Token exchange failed (HTTP ${tokenRes.status}, code ${tokenData?.code ?? "?"})`, 502);
  }
  await env.SIGNALS_KV.put("fyers:access_token", tokenData.access_token, { expirationTtl: 86400 });
  await env.SIGNALS_KV.put("fyers:token_meta", JSON.stringify({
    updated_at: new Date().toISOString(),
    expires_hint: "daily_relogin_required",
  }), { expirationTtl: 86400 });
  return new Response(loginSuccessHtml(), {
    headers: {
      "content-type": "text/html; charset=utf-8",
      "cache-control": "no-store",
      "x-frame-options": "DENY",
      "x-content-type-options": "nosniff",
      "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'",
    },
  });
}

async function handleFyersStatus(env) {
  const meta = (await env.SIGNALS_KV?.get("fyers:token_meta", "json").catch(() => null)) || null;
  const hasToken = !!(await env.SIGNALS_KV?.get("fyers:access_token").catch(() => null));
  return json({ connected: hasToken, ...(meta || {}) });
}

async function handleTrigger(request, env) {
  if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
  if (!(await ingestAuthed(request, env))) return json({ error: "unauthorized" }, 401);
  const body = await readJson(request);
  const market = body.market || "both";
  const slot = body.slot || "plan";
  if (!TRIGGER_MARKETS.includes(market) || !SLOTS.includes(slot)) {
    return json({ error: "invalid market or slot", market: TRIGGER_MARKETS, slot: SLOTS }, 400);
  }
  return triggerActions(env, market, slot);
}

async function triggerActions(env, market, slot) {
  if (!TRIGGER_MARKETS.includes(market) || !SLOTS.includes(slot)) {
    return json({ ok: false, error: "invalid market or slot" }, 400);
  }
  if (!env.GITHUB_TOKEN) return json({ ok: false, error: "GITHUB_TOKEN not configured" }, 503);
  const repo = env.GITHUB_REPO || "sdachary/fno";
  const ghRes = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/fno-daily.yml/dispatches`,
    {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GITHUB_TOKEN}`,
        accept: "application/vnd.github+json",
        "content-type": "application/json",
        "user-agent": "fno-worker",
      },
      body: JSON.stringify({ ref: "main", inputs: { market, slot, force: "true" } }),
    }
  );
  if (ghRes.status === 204) return json({ ok: true, market, slot });
  return json({ ok: false, status: ghRes.status, error: `GitHub dispatch HTTP ${ghRes.status}` }, 502);
}

async function analyzeWithOpenRouter(env, signals, question) {
  if (!env.OPENROUTER_API_KEY) {
    return { ok: false, status: 503, error: "OPENROUTER_API_KEY is not configured on the Worker." };
  }
  const model = env.OPENROUTER_MODEL || "openrouter/free";
  const prompt = `You are a conservative intraday trading research assistant. Analyze this signal JSON and answer the question.\nRules: paper research only, no hype, no guarantees, mention risk, respect NO_TRADE.\n\nQuestion: ${question}\n\nSignals JSON:\n${JSON.stringify(signals).slice(0, 12000)}`;
  let r;
  try {
    r = await fetch("https://openrouter.ai/api/v1/chat/completions", {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.OPENROUTER_API_KEY}`,
        "content-type": "application/json",
        "http-referer": "https://fno.vayalabs.in",
        "x-title": "fno-signals",
      },
      body: JSON.stringify({
        model,
        messages: [{ role: "user", content: prompt }],
        max_tokens: 500,
      }),
      signal: AbortSignal.timeout(45000),
    });
  } catch {
    return { ok: false, status: 502, error: "OpenRouter request failed or timed out." };
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const detail = typeof data?.error?.message === "string" ? data.error.message.slice(0, 200) : "";
    return { ok: false, status: 502, error: `OpenRouter HTTP ${r.status}${detail ? `: ${detail}` : ""}` };
  }
  const answer = data?.choices?.[0]?.message?.content;
  if (typeof answer !== "string" || !answer.trim()) {
    return { ok: false, status: 502, error: "OpenRouter returned no text." };
  }
  return { ok: true, status: 200, answer, model: data?.model || model };
}

async function handleAnalyze(request, env) {
  if (request.method !== "POST") return json({ error: "method not allowed" }, 405);
  if (!(await ingestAuthed(request, env))) return json({ error: "unauthorized" }, 401);
  const body = await readJson(request);
  const market = body.market || "nse_equity";
  if (!MARKETS.includes(market)) return json({ error: "invalid market", allowed: MARKETS }, 400);
  const question = typeof body.question === "string" && body.question.trim()
    ? body.question.trim().slice(0, 2000)
    : "Analyze current setup";
  const signals = await getSignals(env, market);
  if (!signals) return json({ error: "No signals available", market }, 404);
  const res = await analyzeWithOpenRouter(env, signals, question);
  if (!res.ok) return json({ ok: false, error: res.error }, res.status);
  return json({ ok: true, answer: res.answer, model: res.model });
}

async function handleTelegram(request, env) {
  if (request.method !== "POST") return text("OK");
  if (!(await safeEqual(request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "", env.TELEGRAM_WEBHOOK_SECRET || ""))) {
    return json({ ok: false, error: "unauthorized" }, 401);
  }
  const update = await readJson(request);
  const msg = update?.message;
  const chatId = msg?.chat?.id;
  const textMsg = String(msg?.text || "").trim();
  const fromId = String(msg?.from?.id ?? "");

  const allowed = (env.AUTHORIZED_USERS || "").split(",").map((s) => s.trim()).filter(Boolean);
  // Fail closed: unset allowlist or unknown sender -> silent drop, no info leak.
  if (!chatId || !fromId || !allowed.length || !allowed.includes(fromId)) return json({ ok: true });
  if (!textMsg.startsWith("/")) return json({ ok: true });

  try {
    const [rawCmd, ...rest] = textMsg.split(/\s+/);
    const cmd = rawCmd.split("@")[0].toLowerCase();
    const arg = rest.join(" ").trim();
    const origin = new URL(request.url).origin;

    if (cmd === "/start" || cmd === "/help") {
      await tgSend(env, chatId, "fno paper signals (research only, no orders)\n/login - Fyers daily login link\n/status - Fyers token status\n/signals [nse|us]\n/trigger [nse_equity|us_equity|both] [plan|check|close]\n/analyze [nse|us] [question]");
    } else if (cmd === "/login") {
      if (!env.SIGNALS_KV) { await tgSend(env, chatId, "KV binding missing on Worker."); return json({ ok: true }); }
      const nonce = crypto.randomUUID();
      await env.SIGNALS_KV.put(`fyers:login:${nonce}`, "1", { expirationTtl: 600 });
      await tgSend(env, chatId, `Fyers daily login (single-use link, valid 10 min):\n${origin}/api/fyers/auth?t=${nonce}\n\nFyers app redirect URL must be:\n${origin}/api/fyers/callback`);
    } else if (cmd === "/status") {
      const status = await handleFyersStatus(env);
      const d = await status.json();
      await tgSend(env, chatId, d.connected ? `Fyers connected. Updated: ${d.updated_at || "unknown"} (re-login daily)` : "Fyers not connected. Use /login");
    } else if (cmd === "/signals") {
      const market = arg ? normalizeMarket(arg) : "nse_equity";
      if (!market) { await tgSend(env, chatId, "Usage: /signals [nse|us]"); return json({ ok: true }); }
      const signals = await getSignals(env, market);
      if (!signals) { await tgSend(env, chatId, `No signals for ${market} yet. Use /trigger ${market} plan`); return json({ ok: true }); }
      const u = signals?.days?.[0]?.updates?.slice(-1)?.[0] || {};
      const lines = [
        `${market} · ${u.slot || "-"} · ${signals.instrument || "-"}`,
        `Decision: ${u.label || u.decision || "unknown"}`,
      ];
      if (u.contract) lines.push(`Entry ${u.contract.entry} · SL ${u.contract.stop} · TP ${u.contract.target} · Qty ${u.contract.lots}`);
      if (u.no_trade_reason) lines.push(`Reason: ${String(u.no_trade_reason).replaceAll("_", " ")}`);
      lines.push(`Generated: ${signals.generated_at || "-"}`);
      await tgSend(env, chatId, lines.join("\n"));
    } else if (cmd === "/trigger") {
      const parts = arg ? arg.split(/\s+/) : [];
      const market = parts[0] ? (parts[0] === "both" ? "both" : normalizeMarket(parts[0])) : "both";
      const slot = parts[1] || "plan";
      if (!market || !SLOTS.includes(slot)) {
        await tgSend(env, chatId, "Usage: /trigger [nse|us|both] [plan|check|close]");
        return json({ ok: true });
      }
      const r = await triggerActions(env, market, slot);
      const d = await r.json().catch(() => ({}));
      await tgSend(env, chatId, r.ok ? `Triggered ${market}/${slot}. Signals publish in ~1-2 min.` : `Trigger failed: ${d.error || `HTTP ${r.status}`}`);
    } else if (cmd === "/analyze") {
      const parts = arg ? arg.split(/\s+/) : [];
      const mkt = parts[0] ? normalizeMarket(parts[0]) : null;
      const market = mkt || "nse_equity";
      if (mkt) parts.shift();
      const question = parts.join(" ") || "Analyze current setup and key risk.";
      const signals = await getSignals(env, market);
      if (!signals) { await tgSend(env, chatId, `No signals for ${market}`); return json({ ok: true }); }
      const res = await analyzeWithOpenRouter(env, signals, question);
      await tgSend(env, chatId, res.ok ? res.answer.slice(0, 4000) : `Analyze unavailable: ${res.error}`);
    } else {
      await tgSend(env, chatId, "Unknown command. /help");
    }
  } catch (err) {
    await tgSend(env, chatId, `Command error: ${String(err?.message || err).slice(0, 200)}`).catch(() => {});
  }
  return json({ ok: true });
}

async function tgSend(env, chatId, textMsg) {
  if (!env.TELEGRAM_BOT_TOKEN) throw new Error("TELEGRAM_BOT_TOKEN not configured");
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text: String(textMsg).slice(0, 4096) }),
  });
}

function loginSuccessHtml() {
  return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Fyers Connected</title>
<style>body{font-family:system-ui;margin:40px;line-height:1.5;background:#0b0f14;color:#e6edf3} .card{max-width:520px;margin:auto;padding:24px;border:1px solid #30363d;border-radius:12px;background:#161b22} a{color:#7ee787}</style></head>
<body><div class="card"><h2>Fyers connected</h2><p>Access token stored for today. SEBI rules require a fresh login each trading day. You can close this window.</p><p><a href="/">Back to dashboard</a></p></div></body></html>`;
}

export async function onRequest(context) {
  const { request, env } = context;
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  try {
    if (path === "/api/live") return await liveOnRequest({ request });
    if (path === "/api/signals") return await handleSignals(request, env);
    if (path === "/api/decide") return await handleDecide(request, env);
    if (path === "/api/fyers/auth") return await handleFyersAuth(url, request, env);
    if (path === "/api/fyers/callback") return await handleFyersCallback(url, env);
    if (path === "/api/fyers/status") return await handleFyersStatus(env);
    if (path === "/api/trigger") return await handleTrigger(request, env);
    if (path === "/api/analyze") return await handleAnalyze(request, env);
    if (path === "/api/telegram") return await handleTelegram(request, env);
    if (path === "/api/health") return json({ ok: true, service: "fno-worker", ts: new Date().toISOString() });
    return json({ error: "not found", path }, 404);
  } catch (err) {
    return json({ error: String(err?.message || err) }, 500);
  }
}
