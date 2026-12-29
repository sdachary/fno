# Security and privacy

This is a **paper-only research page**. It holds no order path, no live credentials in the repo, and no personal data beyond a paper ledger. The goal is that nobody else can read secrets, change state, or exploit the rendered output.

## Owner-accepted posture (2026-12-29)

- The GitHub repository is public; the live deployment is served by a Cloudflare Worker on `fno.vayalabs.in` (Workers custom domain, not `*.pages.dev`).
- The dashboard is public read-only research. Sensitive operations are token/allowlist protected (see below). **Cloudflare Access** remains available as optional hardening if the owner wants the whole page private; the `fno_app` Oracle role / wallet access remain internal repo/CI secrets.
- No Cloudflare API token is committed. Worker deploy uses a GitHub Actions secret; scheduled signal publish uses a separate ingest secret. Rotate secrets periodically.

## Deployment

- Cloudflare Worker `fno-signals` serves `web/` static assets and `/api/*`.
- `wrangler deploy` (CI on push to `main`) builds/uploads the Worker + assets. KV (`SIGNALS_KV`) and R2 (`DATA_BUCKET`) are bound in `wrangler.toml`.
- GitHub Actions `fno-daily.yml` computes signals and POSTs them to `POST /api/signals?market=...` with `X-Ingest-Key` (`INGEST_SECRET`). It does **not** hold Cloudflare API credentials.
- The legacy Oracle/options snapshot workflow (`fno.yml`) still commits only `web/signals.json` for the options fallback path; it does not deploy the Worker.

## Access control / endpoint auth

- Public read endpoints: `/`, `/signals*.json` (static fallback), `/api/signals` (GET), `/api/live` (GET), `/api/health` (GET), `/api/fyers/status` (GET).
- Protected endpoints (fail closed when secret missing/wrong):
  - `POST /api/signals` — `X-Ingest-Key` must match `INGEST_SECRET`.
  - `POST /api/decide` — `X-Ingest-Key` must match `INGEST_SECRET`.
  - `POST /api/trigger` — `X-Ingest-Key` must match `INGEST_SECRET`.
  - `POST /api/analyze` — `X-Ingest-Key` must match `INGEST_SECRET`; returns clean error when OpenRouter key is missing/invalid.
  - `GET /api/fyers/auth` — requires a one-time nonce minted by an authorized Telegram `/login` command (or valid ingest key for ops).
  - `POST /api/telegram` — verifies `X-Telegram-Bot-Api-Secret-Token` (`TELEGRAM_WEBHOOK_SECRET`) and enforces `AUTHORIZED_USERS` allowlist (silent drop for unknown users).
- `/api/fyers/callback` validates OAuth `state` stored in KV (single-use, TTL) and requires configured app credentials.
- Optional hardening: place Cloudflare Access in front of the whole hostname for owner-only access; if enabled, verify from a logged-out browser that Access challenges before content.

## Secrets

All credentials live in **GitHub repository Secrets** / Cloudflare Worker secrets, never in files, logs or chat.

| Secret | Where | Purpose |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` | GitHub Actions | Worker deploy only |
| `INGEST_SECRET` | GitHub Actions + Worker | Auth for signal publish / protected API calls |
| `GITHUB_TOKEN` (fine-grained, Actions:write on this repo) | Worker | `/api/trigger` dispatches `fno-daily.yml` |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_WEBHOOK_SECRET` / `AUTHORIZED_USERS` | Worker | Telegram bot control (allowlisted, signed webhook) |
| `FYERS_APP_ID` / `FYERS_SECRET` | Worker | Daily OAuth login; token stored in KV with TTL (daily re-login) |
| `OPENROUTER_API_KEY` | Worker (optional) | `/analyze` LLM summary (fails cleanly if missing) |
| `ORACLE_*` | GitHub Actions (legacy options job) | Oracle snapshot workflow only |

- `fno/oracle.py` reads Oracle secrets from the environment, extracts the wallet into a temp directory and never prints a credential.
- Use `scripts/oracle_app_user.sql` to create `fno_app` with least privilege. **Remove ADMIN credentials from GitHub Secrets** once `fno_app` works; never grant DBA to the app user.
- Rotate any secret immediately if exposed. `rotate` is the standing rule. GitHub masks secret values in logs, but a value pasted into shell history is not masked.

## CI hardening

- Dependencies are pinned in `requirements.txt` (`oracledb==26.2.0`); workflows install from that file.
- `backfill-oracle.yml` passes dispatch inputs through `env` and validates them before use. GitHub expressions are never embedded directly in a `run:` shell string.
- Only `fno.yml` is scheduled for the Oracle/options snapshot. `fno-daily.yml` is scheduled for equity and options signals; it carries no Cloudflare deploy token.
- The daily signal job fails closed when `INGEST_SECRET` is missing and does not publish partial unauthenticated data.
- The options lane (`scripts/compute_options_signals.py`) reads only public, no-login sources: the NSE public F&O daily archive (UDiFF bhavcopy) for the genuine NIFTY chain and Yahoo's public option chain for SPY. It stores no credentials and never places an order. US sizing uses declared assumptions (flat fee per round trip, R-multiple target) surfaced in the signal's `evidence.options_lane` block; the flux gate remains the only entry gate and every missing input fails closed to `NO_TRADE`.

## Page output

- Every dynamic value is escaped (`html.escape` for text, `json.dumps` with `<`, `>`, `&`, U+2028/9 escaped for the inline script).
- No external scripts, fonts or CDN references; no analytics; no cookies set by the app.
- `web/_headers` is kept for static-host compatibility: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, restrictive CSP (`frame-ancestors 'none'`, `form-action 'none'`, `connect-src 'self'`).
- Model confidence is always `null` until a real model produces it.

## Data integrity

- The paper book is append-only: corrections are new rows, never edits.
- A missing feed, null threshold or unknown config key returns `NO_TRADE` with a reason; nothing is synthesised.
- The only entry gate is `flux_direction`, derived from thresholds already in `config/conditions.toml`; no hidden or code-side trading parameter exists.

## Live NSE MCP data (observation only)

- `src/fno/livemcp.py` and `functions/api/live.js` call NSE MCP (`https://mcp.nseindia.in/cmmkt/mcp`) server-side. No account, key or secret is needed or stored. A failed call returns `state: unavailable`; no live value is fabricated.
- Live data is never an input to the trading gate/selector/sizing. The page labels it as delayed research data.
- The Worker proxy holds no key, writes nothing, returns `no-store`, and fails closed with `state: unavailable`.

## Out of scope by design

No live trading, order placement, broker order endpoints, payment methods, password login, or user accounts. Adding any of these requires a new owner decision and a separate reviewed change.
