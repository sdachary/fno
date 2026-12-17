# Audit Status — fno (Options Signals Research)

**Date:** 2026-11-29
**Auditor:** opencode (T0 audit)
**Updated:** 2026-12-13 (KAN-370 decision-terminal evidence publication)

---

## Current status (2026-12-17, KAN-407) — open-core public, honest go/no-go measured

**Repository visibility:** `sdachary/fno` is now **public (open-core)**. Owner decision 2026-12-17:
this is research, so no secret or confidential data is exposed — the git history was scanned
(no `.env`, wallet, credential paths or token literals), only public NSE hostnames appear in
tracked files, and `ORACLE_*` / `OLLAMA_BASE_URL` / Cloudflare values remain encrypted GitHub
Actions secrets. Public repos get unlimited hosted-runner minutes, which unblocked this work.

- `config/eval.toml` — owner-set numbers only (`split.train_fraction = 0.67` carried over
  from `run_gonogo.py`, `go_no_go.brier_threshold = 0.25`, `min_labels = 50`,
  `tev.advisory_only = true`). A missing key fails closed as `unconfigured: <section>.<key>`.
- `src/fno/research.py` — rebuilds backtest sessions from chains persisted in Oracle and
  index bars from the Oracle cache; chronological 67/16.5/16.5 train/validation/**frozen
  test** split; fits `baseline.LogisticBaseline` on train only; Brier + reliability on
  validation and once on the sealed test. `tev_probabilities()` returns `None` when
  `OLLAMA_BASE_URL` is unset, so an unavailable endpoint is never a fabricated number.
  A single-class outcome is an honest go/no-go NO with base-rate Brier/reliability, not a crash.
- `scripts/research_pipeline.py` + `.github/workflows/research-train.yml` — dispatch-only,
  fully cloud, with `full` / `count` / `evaluate` modes and a resumable fetch that skips
  dates already in Oracle. `scripts/verify_research.py` prints actual stored counts and
  Brier/reliability. `scripts/oracle_schema.sql` + `src/fno/oracle.py` add the append-only
  `model_evaluation` table.
- Offline: 680 Python + 11 Node tests OK.
- **Cloud evidence (2026-12-17):** the first full-window fetch run `50019181188` hit the
  3-hour runner cap but committed 139 genuine chains; `count` run `50056192313` reported
  `count 139`, first `2024-07-05`, last `2026-12-16`. After making the repo public,
  `evaluate` run `50058510928` finished green: **86 labels**, split **57 / 14 / 15**,
  `state blocked`, reason *single-class training outcomes; no supervised signal to fit*,
  class balance **57 negative / 0 positive**, validation and sealed-test
  `base_rate_control` Brier **0.0** with 1 reliability bin, `tev advisory state
  unavailable`. `VERIFY OK: real labels, a sealed measurement and stored calibration`.
  A Brier of 0.0 here is the **base-rate control** (every outcome was a loss, so predicting
  0 is correct) — it is not evidence of a predictive model. No model was promoted, no
  paper trade was fabricated and no real order was placed.

**Owner decisions (Question tool, 2026-12-17):** tev/Ollama stays **advisory-only**; the
training window is the **continuous genuine chain from 2024-07-05 → now**; both the baseline
go/no-go and the tev calibration ship in one task. The "gap" was a URL artifact — the new
public path returns HTTP 200 for 2024-07-05, 07-08, 08-01, 09-02, 10-01, 10-31, 11-01,
11-04, 2025-01-02 and 2026-12-16. There are no missing records to blame in that window.

## Current status (2026-12-17, KAN-406) — genuine daily chain

**Owner decision (Question tool, 2026-12-17):** source = *another public daily-F&O archive*;
the 2026-12-07 "no intraday feed, daily bars only" decision stands. Verified live: the old
NSE path `/content/historical/DERIVATIVES/.../fo...bhav.csv.zip` 404s after 2024-07-05, while
NSE's newer public path
`https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv.zip`
serves genuine daily rows through 2026-12-16 (2026-12-17 not yet published). No entitlement,
no credentials, no third-party trust and no order path. This is a public archive, not a
licensed feed.

- `src/fno/datasources/nse_public_archive.py` — read-only `DataSource`. UDiFF columns map to
  the legacy bhavcopy row keys the backtest already reads, so gate/features/selector/cost stay
  on one code path. `fetch_chain(day)` returns the raw rows plus provenance (source, URL,
  sha256, counts); a 404 yields a `missing` record with zero rows.
- `scripts/oracle_schema.sql` + `src/fno/oracle.py` — new `option_chain(session_date, symbol)`
  table, chunked CLOB write and whole-CLOB `read()` (never `read(65536)`, which is an offset).
  Empty records are refused, so a missing session cannot erase a real chain.
- `scripts/daily_job.py` — `decide()` reads the chain by date from Oracle through `fo_rows(day,
  conn)`; no local file or synthetic quote in production. Missing chain still fails closed as
  `UNDECIDED (option_chain_unavailable)`. The old "bhavcopy discontinued" wording was replaced
  with the actual reason. The file-glob branch survives only for offline tests.
- `scripts/fetch_chain.py` + `.github/workflows/chain-daily.yml` — dispatch-only, fully cloud:
  fetch on the runner, write Oracle with secrets from env, run the daily job, then
  `scripts/verify_chain_run.py` prints and checks the actual chain count and decision code.
  A green workflow alone is not evidence.
- Offline verification: `PYTHONPATH=src python3 -m unittest discover -s tests -q` → 672 tests OK
  (20 skipped); `node --test tests/test_live_function.mjs tests/test_frontend.mjs
  tests/test_visuals.mjs` → 11 passed. A read-only live probe of 2026-12-16 returned 41,101
  archive rows, 935 NIFTY CE rows and 563 callable candidates.
- **Dispatch evidence (2026-12-17, run `50015355073`, commit `32cf82c`, snapshot `40690d7`)**:
  `fetch_chain.py` persisted **41,101 rows / 935 NIFTY CE** from `nse_public_archive`;
  `daily_job.py` returned rc 0 with `decision TAKE 2026-12-22 26500.0 CE @ 10.55` and a
  **6-row book over 6 days**. `verify_chain_run.py` read **chain_count: 41101**,
  `chain_source: nse_public_archive`, `decision: bullish`, `no_trade_reason: None`,
  `contract_present: True` → `VERIFY OK`. This is a real fill from a genuine chain, not a
  fixture: no synthetic quote was used and no order was placed. The open TAKE now settles
  through the existing dispatch-only `settle-paper.yml` once the next session's chain exists;
  on 2026-12-17 that chain was not yet published, so no exit was fabricated.

## Current status (2026-12-13, KAN-370)

- `web/index.html` is the deployed decision terminal. It reads the published
  Oracle snapshot from `web/signals.json` and refreshes observation-only cash
  market data from `/api/live`; it contains no order path.
- `scripts/daily_job.py` adds the Oracle-backed evidence block to the generated
  snapshot: trading days, closed trades, net expectancy, discipline, ledger,
  model comparison and go/no-go.
- The scheduled daily job writes `public/signals.json`, copies that file only
  to `web/signals.json`, and commits it to `main`. Cloudflare Pages then builds
  `web/` through its native Git integration. There is no Cloudflare deploy
  token and no generated commit loop.
- The `--fetch` step only writes the Oracle index cache when it actually read
  bars. A missing session file leaves the existing archive cache intact, so a
  delayed NSE archive can no longer make the published snapshot look stale by
  erasing its own history (KAN-397).
- **Oracle index cache (root cause found 2026-12-17, fix pushed)**: the
  1,476-session CLOB was overwritten by the daily `--fetch` step on a fresh
  runner. Before `86c17e6` it wrote only the one fetched session; KAN-397's
  merge then removed the `if fetched_bars:` guard, so a `missing` fetch wrote an
  empty array over the cache. CI runs `49941758138` / `49945258360` show the
  collapse (1 session → no cache). A separate regression in `0283479` called
  `lob.read(65536)`; oracledb takes OFFSET first, so small CLOBs read empty and
  large ones loop forever. Fixed locally: `lob.read()`, the empty-fetch guard
  restored, and a read-aware fake LOB in the tests. The cache row still needs a
  `backfill-oracle.yml` re-run to restore the history; until then the job
  correctly fails closed with `insufficient_history`. Pushed at `b50d3cc`.
- **Shadows (2026-12-17):** the advisory-only Ollama challenger is wired in
  `src/fno/models.py` (`POST /v1/systemone`, model `tev1`). It skips cleanly when
  `OLLAMA_BASE_URL` is unset, logs every call, and publishes its opinion only in
  `signals.json.shadow_advisory` — `model_confidence` stays null because no
  shadow model is calibrated or in the decision path. Hosted Jev stays retired.
- **Schema drift (2026-12-17):** once the cache was restored, the daily job
  died with `ORA-00942` — the live DB predates the equity-lab `suggestions`
  table in `scripts/oracle_schema.sql`. `oracle.apply_schema()` now applies the
  committed DDL idempotently from the seed workflow. An uncaught job failure
  exits 3, so a crash is no longer reported green as an honest NO_TRADE (rc 1).
- **Seed must not shrink the cache (2026-12-17):** re-running `seed-oracle.yml`
  to apply the schema wrote the 300-bar CI fixture over the restored 1,468-bar
  archive. `seed_oracle.merge_index_cache()` now merges by date and uses the
  fixture only when the cache is genuinely empty; new sessions win on a date
  collision and a smaller set is never written. Backfill re-dispatched with the
  FO window narrowed to one day so only the index archive is re-fetched.
- **Paper settlements (2026-12-17):** `src/fno/paper.py` closes open TAKE rows
  with the backtest's own exit rules and `ledger.settle`, appending a new book
  row with `settlement_of` instead of editing the entry. `books.system_metrics`
  counts those as closed trades; `divergence_summary` skips them so a close is
  not read as a second decision. The page's ledger now shows settled rows.
  `scripts/settle_paper.py` is dry-run by default and refuses the committed
  300-bar fixture — settling against it would publish a P&L that never happened.
  Needs the real derived archive cache; 5 offline tests added.
- **Cloud-only settlement:** `.github/workflows/settle-paper.yml` is dispatch-only
  and does the whole job on a runner — fetch FO + index, rebuild the derived
  cache with `--rebuild`, settle with `--apply`, then verify the closed book in
  Oracle. No local archive, local DB or committed fixture prices are involved.
  The backfill re-run restored 900 index sessions (enough for the 60-session
  warm-up gate), and run `49993022658` is the first cloud settlement. It
  completed green: 1,468 index bars / 866 sessions built on the runner, but
  **0 open entries** — the book has 4 rows and none is an unsettled TAKE, the
  honest result while the option feed is absent. A follow-up daily run
  (`50008375828`) publishes `UNDECIDED (option_chain_unavailable)` with no
  crash. A fresh checkout has no `public/`, so `run()` now creates it.
- **Eval gate / go-no-go:** the `run_eval.eval_set` mismatch was fixed on `main`
  in `2ec0950` and is pinned by `tests/test_finance_eval.py`. The fno go/no-go
  gate and the missing real feed both fail closed (`option_chain_unavailable`,
  `insufficient_history`, exit 2); neither needs a code change.
- Missing values remain unavailable; a real zero is still shown as zero. The
  frontend covers both published daily slots, clears its loading state after
  either feed fails, and retains the last successful live snapshot on a
  transient refresh failure.
- The historical T0 audit and implementation plan below are retained as
  history. The owner decisions and current publication flow above supersede
  stale references to a direct Actions deploy or a deleted workflow.

---

## Owner Decisions (2026-11-29)

| Decision | Detail |
|----------|--------|
| **Starter page** | Market status with flux animation (money flow, market momentum visualization) |
| **Broker API** | Retired — no broker source, credentials or files remain. Option-chain history comes from the archived NSE bhavcopy in Oracle. |
| **NSE MCPs** | Retained as research-only adapters (`NSEMCPDataSource`, `NSEDirectDataSource`). Production deliberately uses the direct NSE archive fetch in `src/fno/nse.py` because the MCP endpoint is local-only and serves the same daily data. Owner decision 2026-12-07: **no intraday feed** — page refresh is presentation-level over daily bars. |
| **market-lab ideas** | Adopted as ideas only (MIT, attribution in `third_party/NOTICE.md`): Swing Lab structure (`src/fno/swinglab.py`), Sector Map / relative strength (`src/fno/sector.py`) and dark-card visual style on the flux page. No donor runtime code, numpy/pandas or localhost server was brought in. |
| **NSE cm-market MCP** | Wired as an **observation-only** live cash-market snapshot (`src/fno/livemcp.py`): Nifty quote, sector indices and breadth, 1-3 min delayed, no key, no order book/greeks. Does not feed the gate or any trade decision. Provider says data is for education/research, not real-time trading; see `docs/SECURITY.md`. |
| **Live vs evidence cadence** | Fully stateless compute: the browser polls the Pages Function every 30 s for live data; GitHub Actions runs **once per session** at 10:15 UTC (15:45 IST) to rebuild the paper book and daily-bar snapshot, then commits only `web/signals.json`. The live view does not wait for CI. |
| **Phase 4 go/no-go** | `scripts/run_gonogo.py` + `gonogo.yml` (dispatch-only): builds labels from the fetched archive, fits a stdlib logistic baseline on an earlier split, evaluates on a later split with Brier/reliability, a base-rate control and a permutation p-value; stores the result in Oracle config. No model enters the decision path. |
| **Oracle research cycle** | `src/fno/oracle_cycle.py` + `scripts/run_cycle_oracle.py` + `cycle.yml` (dispatch-only): the shared `fno.cycle` logic writes strategies, runs, weakness and feedback to append-only Oracle audit tables instead of local JSONL. It fails closed with `no_candidates` until owner thresholds are set. |
| **Personal entry conditions** | Flux-derived (2026-12-06): sole gate `flux_direction=bullish`, using the existing `bullish_momentum` threshold; no new numeric thresholds |
| **Yahoo Index Source** | **IMPLEMENT** — cross-check source for Nifty/Bank Nifty |
| **LogisticBaseline training** | Free tier AI APIs or Oracle Flex VM (later) |
| **Ollama/Jev** | Laya (MLX) and hosted Jev retired; local Ollama `/v1/systemone` (model `tev1`) is the planned model path, now wired as an advisory-only shadow challenger. Skipped when `OLLAMA_BASE_URL` is unset; its opinion goes to `signals.json.shadow_advisory`, never to `model_confidence` or the decision. |
| **Paper capital** | INR 1,00,000 default, **configurable at runtime** (may increase) |
| **Total loss cap** | INR 30,000 default, **scales with capital** (30% of capital) |
| **Deployment** | Cloudflare Pages `fno-signals` behind Cloudflare Access; native Git integration builds `web/` + `functions/` on push to `main`. The scheduled job commits only the generated `web/signals.json`; no deploy token exists in CI. |
| **GitLab option** | May move repo to GitLab |

---

## Revised Architecture (Post-Decisions)

### Removed
- `src/fno/models.py` OllamaDecisionModel — not available
- `src/fno/models.py` LogisticBaseline — deferred (free tier AI later)
- `config/conditions.toml` starter defaults — pivot to visual flux approach
- `Containerfile` — not needed (Cloudflare Pages serves static)
- `run-local.sh` — not needed (Cloudflare Pages serves static)
- `.github/workflows/fno.yml` — runs tests and the stateless Oracle-backed daily job, then commits the generated snapshot for the native Pages build

### Added/Changed
- **DataSource interface** (`src/datasources/base.py`) — common interface for NSE + Yahoo
- **NSE MCP integration** — zero local dependency, Cloudflare Workers compatible
- **Yahoo Index Source** — cross-check for `^NSEI` / `^NSEBANK`
- **Market status page** — flux animation showing money flow + momentum
- **Configurable capital/loss caps** — runtime input, not hardcoded
- **signals.json output** — Section 7 schema for page consumption
- **Cloudflare Pages deployment** — static HTML + JSON, no server needed

### Retained (Core Engine)
- `src/fno/nse.py` — bhavcopy fetcher, lot-size derivation, gap classification
- `src/fno/features.py` — 10 features (trend, RSI, MACD, ATR%, volume_ratio, breadth, PCR, OI change, DTE)
- `src/fno/gates.py` — condition gate (simplified, visual-driven)
- `src/fno/contract.py` — contract selector (risk-budgeted)
- `src/fno/ledger.py` — paper ledger (ask/bid + slippage + charges)
- `src/fno/guardrails.py` — policy validation (updated for configurable caps)
- `src/fno/books.py` — two books, divergence tracking
- `src/fno/backtest.py` — rules-only backtest (for validation)
- `src/fno/labels.py` — label set builder
- `src/fno/panel.py` — page renderer (updated for flux + signals.json)
- Tests — updated for new architecture

---

## File-by-File Table (Revised)

| File | Status | Action |
|------|--------|--------|
| `src/fno/nse.py` | **Keep** | Core data source, enhance for MCP |
| `src/fno/features.py` | **Keep** | Core features |
| `src/fno/gates.py` | **Simplify** | Visual-driven, fewer hard gates |
| `src/fno/contract.py` | **Keep** | Contract selector |
| `src/fno/ledger.py` | **Keep** | Paper ledger |
| `src/fno/guardrails.py` | **Update** | Configurable caps, runtime capital |
| `src/fno/books.py` | **Keep** | Two books, divergence |
| `src/fno/backtest.py` | **Keep** | Validation engine |
| `src/fno/labels.py` | **Keep** | Label builder |
| `src/fno/models.py` | **Keep + extend** | Interface + NullModel plus the advisory-only `OllamaShadowModel`; no model enters the decision path |
| `src/fno/gonogo.py` | **Keep** | Go/No-Go evaluation |
| `src/fno/panel.py` | **Rewrite** | Flux animation + signals.json consumer |
| `src/fno/daily_job.py` | **Rewrite** | Cloudflare Worker compatible, emit signals.json |
| `src/fno/spread.py` | **Keep** | Credit spreads |
| `src/fno/stock_scanner.py` | **DELETE** | Unused stub |
| `src/datasources/base.py` | **NEW** | DataSource interface |
| `src/datasources/nse_mcp.py` | **NEW** | NSE via MCP |
| `src/datasources/yahoo.py` | **NEW** | Yahoo Index cross-check |
| `config/policy.toml` | **Update** | Capital/loss caps as runtime-configurable |
| `config/conditions.toml` | **Simplify** | Visual flux config |
| `Containerfile` | **DELETE** | Cloudflare Pages serves static |
| `run-local.sh` | **DELETE** | Cloudflare Pages serves static |
| `.github/workflows/` | **DELETE** | Cloudflare Pages handles deploy |

---

## Implementation Plan (Next Tasks)

### T1: Upstream Review (DEFERRED)
Owner wants to proceed directly to implementation. T1 (day-trader-skill review) deferred.

### T2: Config & Calendar Layer (UPDATED)
- `config/policy.toml`: Make `paper_capital_inr` and `default_total_loss_rupee_cap` runtime-configurable with defaults
- `config/conditions.toml`: Simplify to visual flux parameters
- IST timezone helpers, trading-day/expiry helpers from `docs/facts.md`

### T3: Data Sources (UPDATED)
- **DataSource interface** (`src/datasources/base.py`)
- **NSE MCP** (`src/datasources/nse_mcp.py`) — Cloudflare Worker compatible, zero local deps
- **Yahoo Index Source** (`src/datasources/yahoo.py`) — `^NSEI`, `^NSEBANK`, cached, backoff on 429
- **Candle schema** with timezone-aware timestamps
- **Data quality module** (gaps, duplicates, missing strikes)

### T4: Features & Visual Gate
- Keep features from `features.py`
- Simplify gate: visual flux state (money flow direction, momentum strength) → entry bias
- Output: per-rule pass/fail + overall bias (bullish/neutral/bearish/no_trade)

### T5: Backtest & Costs
- Keep existing backtest for validation
- Cost model from `ledger.py` (already correct)

### T6: Time Machine (DEFERRED)
- Defer until visual flux approach validated

### T7: Contract Selector, Sizing, Risk
- Keep `contract.py` + `ledger.py` (already correct)
- Tests for configurable caps

### T8: Models (SIMPLIFIED)
- Keep `DecisionModel` interface + `NullModel` + JSONL logging
- Remove `LogisticBaseline` + `OllamaDecisionModel`
- Add placeholder for free-tier AI later

### T9: Outputs & Page (MAJOR REWRITE)
- **signals.json** emitter (Section 7 schema)
- **Flux animation page** — Canvas/WebGL money flow visualization:
  - Market status (Nifty/Bank Nifty) with animated particles showing money flow
  - Momentum vectors (direction + magnitude)
  - Two updates/day side by side (09:00 plan, 12:00 check)
  - Contract card when trade signaled
  - Ledger + model comparison (NullModel only for now)
- Dark/light themes, mobile-first, no external scripts
- Cloudflare Pages compatible (static HTML + JSON)

### T10: Cloudflare Pages Deployment
- `wrangler.toml` for Cloudflare Pages
- GitHub integration (user will configure)
- GitHub Actions deploys the page after a successful stateless daily run

---

## Updated Risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| **No live option chain after 2024-07-05** | Paper forward test needs option data | NSE MCP provides bhavcopy to 2024-07-05; need alternative for forward test |
| **NSE MCP reliability** | Zero local deps means dependent on MCP uptime | Cloudflare Workers has high availability; cache responses |
| **Yahoo rate limits on cloud IPs** | Cross-check may fail | Cache heavily, backoff on 429, mark as research-only |
| **Flux animation performance** | Mobile devices, low-end | Canvas-based, requestAnimationFrame, reduced-motion support |
| **Configurable caps at runtime** | Must persist across sessions | URL params + localStorage, validated on load |
| **Cloudflare Pages limits** | 25MB file size, 1000 files | signals.json + index.html well under limits |

---

## Questions for Owner (Updated)

1. **Flux animation spec:** Any reference implementation or design for the money flow visualization? (particles? sankey? vector field?)

2. **NSE MCP:** Do you have an existing NSE MCP server, or should I implement a Cloudflare Worker that proxies `nsearchives.nseindia.com`?

3. **Forward test data:** After 2024-07-05, no free option chain exists. How to run 50-day paper forward test? (Synthetic? Paid API later?)

4. **signals.json schema:** Section 7 schema OK, or modify for visual flux approach?

5. **Capital input UI:** Runtime configurable — modal on first load? URL param? localStorage?

6. **Two updates/day timing:** 09:00 IST plan / 12:00 IST check — confirm, or make configurable?

---

## Next Task

**T2: Config & Calendar Layer** — Update `policy.toml` for configurable caps, simplify `conditions.toml`, add IST helpers. Then **T3: Data Sources** — DataSource interface + NSE MCP + Yahoo.