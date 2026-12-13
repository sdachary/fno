# Security and privacy

This is a **private, paper-only research page**. It holds no order path, no
live credentials in the repo, and no personal data beyond a paper ledger. The
goal is that nobody else can read the page, change the data, or exploit the
rendered output.

## Owner-accepted posture (2026-12-06)

The owner confirms that the GitHub repository is private, the Oracle secrets
were set personally, and access to the system is **through Cloudflare Pages
only**. Therefore:

- Keeping the personally-set Oracle credentials in GitHub Secrets is accepted
  for now; the least-privilege `fno_app` user is optional hardening, not a
  blocker. Rotate the secrets periodically.
- No Cloudflare API token is used in CI: Pages is connected to the GitHub repo
  and builds `web/` natively on push.
- Cloudflare Access on the Pages URL is the access-control boundary that must
  be enabled and verified.

## Deployment

Cloudflare Pages is connected to `sdachary/fno` with build output `web/`.
Every push to `main` builds and deploys the static frontend plus
`functions/api/live.js`. The scheduled daily job publishes evidence by copying
only its generated `public/signals.json` to `web/signals.json` and committing
that file with the job-scoped `GITHUB_TOKEN`; it never replaces the frontend
and never runs again on that generated push. No Cloudflare token is stored in
GitHub Secrets and the browser never calls Cloudflare's API. Access protects
both the page and `/api/live`.

## Access control (manual, in Cloudflare)

- The page is deployed to Cloudflare Pages project `fno-signals`.
- **Cloudflare Access must be enabled on `fno-signals.pages.dev`** with a policy
  allowing only your identity (SSO/email/OTP). This is the only authentication
  surface; deliberately no login code exists in this repo (`AGENTS.md` rule).
- Verify from a logged-out browser/incognito: you must be challenged, not see
  the page. Re-check after any Pages project change.
- The Pages Git integration must point only at this repository and branch
  `main`; do not enable unauthenticated preview deployments.

## Secrets

All credentials live in **GitHub repository Secrets**, never in files, logs or
chat:

| Secret | Purpose |
|---|---|
| `ORACLE_USER` / `ORACLE_PASSWORD` | least-privilege `fno_app` account (see below) |
| `ORACLE_DSN` | wallet TNS alias, e.g. `fnodb_high` |
| `ORACLE_WALLET_BASE64` | base64 of the wallet **ZIP** |
| `ORACLE_WALLET_PASSWORD` | only if the wallet has no auto-login file |

- `fno/oracle.py` reads them from the environment, extracts the wallet into a
  `tempfile.TemporaryDirectory` (0700) and lets the process exit clean it up.
  It never prints a credential.
- Use `scripts/oracle_app_user.sql` to create `fno_app` with SELECT/INSERT on
  `book_rows`, SELECT/INSERT/UPDATE on `manifest` and `config`, and
  SELECT/INSERT/UPDATE/DELETE on `index_cache`. **Remove the ADMIN credentials
  from GitHub Secrets** once `fno_app` works; never grant DBA to the app user.
- Rotate the wallet and `fno_app` password immediately if a workflow log, a
  laptop or a chat message may have exposed them. GitHub masks secret values in
  logs, but a base64 wallet pasted into a shell history is not masked.

## CI hardening

- Dependencies are pinned in `requirements.txt` (`oracledb==26.2.0`); every
  workflow installs from that file, so a new upstream release cannot enter a
  run silently.
- `backfill-oracle.yml` passes dispatch inputs through `env` and validates them
  with `date.fromisoformat` before use. GitHub expressions are never embedded
  directly in a `run:` shell string.
- Secret-presence checks gate on job `env`, not step-level `if:` (GitHub rejects
  a workflow that references `secrets` in a step condition).
- Only `fno.yml` is scheduled, weekdays only (`1-5`). `seed-oracle.yml` and
  `backfill-oracle.yml` are dispatch-only: nobody can trigger them by pushing.
- The daily job is stateless: the runner keeps no book, manifest or cache.
  Nothing sensitive is written to the artifact; only `index.html`,
  `signals.json` and `_headers` are archived.
- Only the `daily` job receives `contents: write`. It stages only
  `web/signals.json`; the test job keeps read-only repository permission.
  A byte-identical snapshot creates no commit, and the job is disabled for
  `push` events so the generated commit cannot loop.

## Page output

- Every dynamic value is escaped (`html.escape` for text, `json.dumps` with
  `<`, `>`, `&`, U+2028/9 escaped for the inline script).
- No external scripts, fonts or CDN references; no analytics; no cookies set by
  the app. Access cookies belong to Cloudflare Access only.
- `web/_headers` (mirrored from `config/_headers`) is deployed with the page: `X-Frame-Options:
  DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, a
  restrictive CSP (`frame-ancestors 'none'`, `form-action 'none'`,
  `connect-src 'self'`), with `unsafe-inline` only for the page's own inline
  JS/CSS.
- Model confidence is always `null` until a real model produces it — a fake
  probability on a private page would still be misinformation.

## Data integrity

- The paper book is append-only: corrections are new rows, never edits.
- A missing feed, null threshold or unknown config key returns `NO_TRADE` with a
  reason; nothing is synthesised.
- The only entry gate is `flux_direction`, derived from thresholds already in
  `config/conditions.toml`; no hidden or code-side trading parameter exists.

## Live NSE MCP data (observation only)

- `src/fno/livemcp.py` calls `https://mcp.nseindia.in/cmmkt/mcp` (override with
  `NSE_CM_MCP_URL`) using stdlib JSON-RPC. No account, key or secret is needed
  or stored. A failed call returns `state: unavailable`; no live value is
  fabricated.
- Tools used: `cm_get_index_quote` (NIFTY 50), `cm_get_live_indices`
  (sectoral), `cm_get_market_wrap` (breadth). This is cash-market data, 1-3 min
  delayed. It has **no order book, no option chain and no greeks**.
- It is never an input to `flux_direction`, the selector, sizing or the paper
  book. The provider states the feed is for education/research, not real-time
  trading; the page labels it as delayed research data.
- Browser-to-NSE calls are blocked by CORS (the MCP allows only NSE origins), so
  `functions/api/live.js` is a same-origin Pages Function that performs the
  proxy server-side. It holds no key, writes nothing, returns `no-store`, and
  fails closed with `state: unavailable`. Cloudflare Access protects that route
  exactly as it protects the static page.

## Out of scope by design

No live trading, order placement, broker order endpoints, payment methods,
password login, or user accounts. Adding any of these requires a new owner
decision and a separate reviewed change.
