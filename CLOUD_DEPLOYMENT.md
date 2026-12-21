# FNO Cloud Deployment (single Cloudflare Pages project)

**Cost: $0/month.** One Pages deployment (static `web/` + Pages Functions in `functions/`). No separate Workers.

## What runs where

| Piece | Runs on |
|---|---|
| Dashboard UI | Cloudflare Pages (`web/`) |
| API (`/api/*`, signals, Fyers OAuth, Telegram webhook, trigger, analyze) | Cloudflare Pages Functions (`functions/`) |
| Signals compute / Yahoo fetch | GitHub Actions (`.github/workflows/fno-daily.yml`) |
| State (latest signals, fyers token, decisions) | Cloudflare KV (`SIGNALS_KV`) |
| History/archive | Cloudflare R2 (`DATA_BUCKET`) |

## 1) Create Cloudflare resources (wrangler)

```bash
cd fno
wrangler login
wrangler r2 bucket create fno-data
wrangler kv namespace create SIGNALS_KV
wrangler kv namespace create SIGNALS_KV --preview
# or: ./scripts/cf_setup.sh fno-signals fno-data
```

Note the KV namespace IDs printed by wrangler.

## 2) Wire the repo to Cloudflare Pages (one project)

Cloudflare Dashboard → Pages → create project → connect `sdachary/fno`.

Build settings:
- Framework preset: None
- Build command: *(empty)*
- Build output directory: `web`

`wrangler.toml` is included for local/dev consistency; Pages dashboard bindings are the source of truth for production.

### Pages bindings (Settings → Functions)
- KV namespace binding: `SIGNALS_KV` = `<your KV namespace id>`
- R2 bucket binding: `DATA_BUCKET` = `fno-data`

### Pages env vars / secrets (Settings → Environment variables)
Secrets:
- `FYERS_APP_ID` (Fyers app_id, e.g. `XXXXXX-100`)
- `FYERS_SECRET`
- `GITHUB_TOKEN` (fine-grained PAT with Actions:write on `sdachary/fno`)
- `TELEGRAM_BOT_TOKEN`
- `AUTHORIZED_USERS` (comma-separated Telegram numeric user IDs)
- `OPENROUTER_API_KEY` (optional, for `/analyze`)

Vars:
- `GITHUB_REPO` = `sdachary/fno`

## 3) GitHub Actions secrets/vars (publishes signals to KV/R2)

Repo → Settings → Secrets and variables → Actions:

Secrets:
- `CLOUDFLARE_API_TOKEN` (Workers R2 Storage:Edit + Workers KV Storage:Edit + Pages:Read as needed)
- `CLOUDFLARE_ACCOUNT_ID`
- `CF_KV_NAMESPACE_ID` (the production KV namespace id)

Vars (optional):
- `CF_R2_BUCKET` = `fno-data`
- `FNO_CAPITAL` = `100000`
- `FNO_RISK_PCT` = `0.0085`
- `FNO_STRATEGY` = `momentum`

The workflow fetches Yahoo 5m bars, computes signals, then publishes via `wrangler kv key put` / `wrangler r2 object put` (no S3 keys).

## 4) Fyers app (daily login, SEBI-compliant)

Create a Fyers API app (non-trading/data as per your setup). Set redirect URL to:

```
https://<your-pages-domain>/api/fyers/callback
```

Login (once per day after ~06:00 IST):
- Mobile/web: open `https://<your-pages-domain>/api/fyers/auth`
- Telegram: `/login` (bot replies with link)

Token is stored in KV (TTL 1 day). No refresh-token flow.

## 5) Telegram bot

Create bot via @BotFather, set `TELEGRAM_BOT_TOKEN` secret. Then set webhook:

```bash
curl -X POST "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  -H content-type:application/json \
  -d '{"url":"https://<your-pages-domain>/api/telegram"}'
```

Commands: `/login`, `/status`, `/signals nse_equity|us_equity`, `/trigger [market] [slot]`, `/analyze [market] [question]`.

## 6) Local dev / manual deploy

```bash
# local (needs wrangler login; uses preview bindings if configured)
wrangler pages dev web

# manual deploy (if not using Git integration)
wrangler pages deploy web --project-name fno-signals
```

## 7) Test checklist

- `GET /api/health` → `{ok:true}`
- `GET /api/signals?market=nse_equity` → signals JSON (after workflow run)
- `GET /api/fyers/auth` on mobile → redirects to Fyers → callback stores token → `/api/fyers/status` shows connected
- Telegram `/login`, `/status`, `/signals nse_equity`, `/trigger both plan`
- GitHub Actions manual dispatch `market=both slot=plan` publishes to KV/R2

## Notes / safety

- Paper/research only. No order placement.
- F&O options forward test remains blocked until a genuine live option chain source exists.
- Signals fail closed (NO_TRADE) when gates/data are missing.
- `AUTHORIZED_USERS` must be set before exposing Telegram webhook publicly.
