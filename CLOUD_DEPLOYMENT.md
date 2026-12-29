# FNO Cloud Deployment (one Cloudflare Worker)

**Cost: $0/month** on Cloudflare free tier (Worker + Static Assets + KV + R2) plus GitHub Actions minutes for the public repo.

## What runs where

| Piece | Runs on |
|---|---|
| Dashboard UI + static fallback JSON | Cloudflare Worker static assets (`web/`, binding `ASSETS`) |
| API (`/api/*`, signals ingest/read, Fyers OAuth, Telegram webhook, trigger, analyze) | Cloudflare Worker (`worker.js` -> `functions/api/[[path]].js`) |
| Signals compute / Yahoo fetch | GitHub Actions (`.github/workflows/fno-daily.yml`) |
| Options signals (paper) | GitHub Actions — NSE public F&O archive + Yahoo options (no login) |
| Worker deploy | GitHub Actions (`.github/workflows/deploy-worker.yml`) |
| State (latest signals, fyers token, decisions) | Cloudflare KV (`SIGNALS_KV`) |
| History/archive | Cloudflare R2 (`DATA_BUCKET`) |

## 1) Cloudflare resources

Already provisioned in account `sdachary` (zone `vayalabs.in`):
- KV namespace: `SIGNALS_KV` id `67f162a8c80847e7813fe3d82d6f9bbc`
- R2 bucket: `fno-data`
- Worker custom domain route: `fno.vayalabs.in` -> `fno-signals`

`wrangler.toml` is the source of truth for bindings/routes.

## 2) GitHub Actions secrets/vars

Repo secrets:
- `CLOUDFLARE_API_TOKEN` (Workers deploy + KV/R2 read/write as needed)
- `CLOUDFLARE_ACCOUNT_ID` (`58282ee997b7a801c27e7d0276f9ae8e`)
- `INGEST_SECRET` (random; must match Worker secret `INGEST_SECRET`)
- `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` (optional notify step in fno-daily)

Repo variable:
- `FNO_PAGES_URL=https://fno.vayalabs.in` (publish target for fno-daily)

## 3) Worker secrets (Cloudflare)

Set with `wrangler secret put <NAME>` (never print values):
- `INGEST_SECRET` — same value as GitHub `INGEST_SECRET`
- `GITHUB_TOKEN` — fine-grained PAT with Actions: Read+Write on `sdachary/fno` (for `/trigger`)
- `TELEGRAM_BOT_TOKEN` — chosen bot token
- `TELEGRAM_WEBHOOK_SECRET` — random secret; also passed to Telegram `setWebhook`
- `AUTHORIZED_USERS` — comma-separated Telegram numeric user IDs (fail-closed if empty)
- `FYERS_APP_ID` — Fyers app id (`A98F1U74PT-100`)
- `FYERS_SECRET` — Fyers secret id
- `OPENROUTER_API_KEY` — optional; `/analyze` returns a clean error when missing/invalid

## 4) Fyers daily login (SEBI-compliant)

In the Fyers developer app for `FYERS_APP_ID`, set Redirect URL to:

```text
https://fno.vayalabs.in/api/fyers/callback
```

Then daily: send `/login` to the Telegram bot, open the one-time link on phone, complete Fyers login. The Worker stores the access token in KV with TTL (daily re-login required).

## 5) Telegram webhook

```bash
curl -sS -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  -H content-type:application/json \
  -d '{
    "url":"https://fno.vayalabs.in/api/telegram",
    "secret_token":"'"$TELEGRAM_WEBHOOK_SECRET"'",
    "allowed_updates":["message"]
  }'
```

Verify:

```bash
curl -sS "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/getWebhookInfo"
```

Commands: `/login`, `/status`, `/signals [nse|us]`, `/trigger [nse|us|both] [plan|check|close]`, `/analyze [nse|us] [question]`.

## 6) Deploy / verify

```bash
cd fno
CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=58282ee997b7a801c27e7d0276f9ae8e npx wrangler deploy
curl -sS https://fno.vayalabs.in/api/health
curl -sS "https://fno.vayalabs.in/api/signals?market=nse_equity"
```

Manual signal publish test (uses ingest key):

```bash
curl -sS -X POST "https://fno.vayalabs.in/api/signals?market=nse_equity" \
  -H "X-Ingest-Key: $INGEST_SECRET" -H "content-type: application/json" \
  --data-binary @public/signals.nse_equity.json
```

## 7) Test checklist

- `GET /api/health` → `{ok:true,service:"fno-worker"}`
- `GET /api/signals?market=nse_equity` / `us_equity` after workflow run
- Dashboard loads at `https://fno.vayalabs.in` and shows published slots
- Telegram `/status`, `/signals nse`, `/trigger both plan` work only for `AUTHORIZED_USERS`
- `/api/trigger` and `/api/analyze` reject requests without `X-Ingest-Key`
- Fyers `/login` link works on mobile and callback stores token

## Notes / safety

- Paper/research only. No order placement.
- Signals fail closed (NO_TRADE / unavailable) when data is missing.
- Do not print secrets. Rotate any token that was pasted into chat/logs.
