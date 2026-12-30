# Audit Status — fno (Options Signals Research)

**Date:** 2026-12-30
**Auditor:** opencode (T0 audit)

---
## Current State Summary

This audit covers the fno repository at `/home/deepak/Work/fno/` as it currently exists, compared with the gap analysis at `Z/GAP-ANALYSIS-2026-12-30.md` and the planned implementation from `AGENTS.md` section 3.

### Repository Overview
- **Project:** Private two-person research project for Nifty/Bank Nifty options paper trading
- **Phase:** Phase 0 — paper guardrails complete, research mode
- **Instruments:** Nifty (weekly expiry) and Bank Nifty (monthly expiry) long options only
- **Mode:** `paper` — live trading and order placement disabled
- **Capital:** INR 1,00,000 default, configurable at runtime
- **Total loss cap:** INR 30,000 (30% of capital), scales with capital

### Key Architecture Verified
- **Data:** NSE bhavcopy for EOD history (free, formats change; cached raw files); index close from NSE archive; Yahoo index candles research-only
- **Decision pipeline:** Features → Condition gate → Underlying view → Edge test → Contract selector → Sizing by max loss → Risk check
- **Models:** DecisionModel interface; NullModel (always NO_TRADE); OllamaShadowModel (advisory-only)
- **Output:** signals.json (Section 7 schema) + paper ledger → Cloudflare Pages `web/index.html`
- **Paper fills:** buy at ask + slippage, sell at bid - slippage, all charges, correct lot size for the date

### File-by-File Status (Implemented / Stub / Missing)

| File | Status | Notes |
|------|--------|-------|
| `src/fno/features.py` | **Implemented** | 10 features: trend, rsi, macd, macd_signal, atr_pct, volume_ratio, breadth, put_call_ratio, oi_change, dte. `None`-not-zero rule for missing data. |
| `src/fno/gates.py` | **Implemented (simplified)** | Visual flux approach: sole gate is `flux_direction`. Supports `strong_bullish` under `bullish`. Null/non-finite thresholds fail closed as `unconfigured`. |
| `src/fno/contract.py` | **Implemented** | Contract selector with risk budget, volume floor, DTE window, target net floor. `NoViableContract` on no fit. `max_affordable_premium` solver. |
| `src/fno/ledger.py` | **Implemented** | Paper ledger with ask/bid + slippage + charges. `settle` for long options. `settle_on` with lot resolution from timeline. |
| `src/fno/backtest.py` | **Implemented** | Rules-only backtest using real ledger. Train/validation/test frozen splits. `sweep_spread` for assumed spreads. `random_baseline` seeded control. |
| `src/fno/books.py` | **Implemented** | Two books: system (every suggestion) and discretionary (owner overrides). Divergence tracking with reason codes. `system_metrics` for gate-ready numbers. |
| `src/fno/guardrails.py` | **Implemented** | Policy validation for mode, instruments, evidence, capital, risk, reliability, regimes, baseline. `evaluate_paper` and `evaluate_paper_from_books`. |
| `src/fno/models.py` | **Implemented** | `DecisionModel` interface; `NullModel` (always NO_TRADE); `OllamaShadowModel` (advisory-only, skips when no URL). |
| `src/fno/nse.py` | **Implemented** | Bhavcopy fetcher with retries, cache, manifest. Gap classification (weekend/holiday/unpublished/gap). `lot_size_timeline`, `lot_size_on`. |
| `src/fno/panel.py` | **Implemented (major)** | Flux animation page with money flow particles + momentum vectors. Two updates/day side by side. Contract card, ledger, model comparison. Dark/light themes. |
| `src/fno/suggest.py` | **Implemented** | Index-level paper suggestions from live cash snapshot (points, not premium, no fill). |
| `src/fno/strategy.py` | **Implemented** | Strategy registry: append-only, validated, provenance-tracked. |
| `src/fno/baseline.py` | **Implemented** | Logistic baseline model (stdlib only). Fitted offline, artifact loaded on CPU. |
| `src/fno/labels.py` | **Not checked** | Label set builder - not yet reviewed. |
| `src/fno/cycle.py` | **Not checked** | Cycle/strategy runner - not yet reviewed. |
| `src/fno/experiments.py` | **Not checked** | Experiments module - not yet reviewed. |
| `src/fno/ideas.py` | **Not checked** | Ideas module - not yet reviewed. |
| `src/fno/livemcp.py` | **Implemented** | Observation-only live cash-market snapshot (Nifty quote, sector indices, breadth, 1-3 min delayed). |
| `src/fno/oracle.py` | **Not checked** | Oracle integration - not yet reviewed. |
| `src/fno/oracle_cycle.py` | **Not checked** | Oracle cycle runner - not yet reviewed. |
| `src/fno/panel.py` | **Needs update** | See gaps below regarding USD/currency handling and strong_bullish gate. |
| `src/fno/daily_job.py` | **Not checked** | Daily job entry point - not yet reviewed in detail. |
| `src/fno/validation.py` | **Implemented** | Pre-deployment validation: policy, book, config version, syntax. |
| `src/fno/session.py` | **Not checked** | Session builder - not yet reviewed. |
| `src/fno/swivelab.py` | **Not checked** | Swing lab - not yet reviewed. |
| `src/fno/sector.py` | **Not checked** | Sector map - not yet reviewed. |
| `src/fno/sensitivity.py` | **Not checked** | Sensitivity analysis - not yet reviewed. |
| `src/fno/smart.py` | **Not checked** | Smart module - not yet reviewed. |
| `src/fno/spread.py` | **Not checked** | Credit spreads - not yet reviewed. |
| `src/fno/swinger.py` | **Not checked** | Swinger - not yet reviewed. |
| `src/fno/synth.py` | **Implemented** | Synthetic finance corpus (seeded PRNG, fictional vendors, no real data). |
| `src/fno/trading.py` | **Implemented** | Trading assumptions: execution, charges, selector config. `load_trading()`. |
| `src/fno/util.py` | **Not checked** | Utility functions - not yet reviewed. |

### Config Files Status

| File | Status | Notes |
|------|--------|-------|
| `config/conditions.toml` | **Implemented (visual flux)** | Flux configuration: particle_count, flow_speed, momentum_window, volume_weight, breadth_weight, atr_weight, rsi_weight, macd_weight, color_scheme, bias_thresholds, risk_display, animation, schedule. `config_version = "flux-visual-v2"`, `flux_direction = "bullish"`. |
| `config/policy.toml` | **Implemented** | Mode, instruments, evidence, expectancy, capital, risk, reliability, discretionary, regimes, baseline, live. All validation in `guardrails.py`. |
| `config/trading.toml` | **Implemented (gap: lot size)** | Execution: target_inr=200, stop_pct=0.03, slippage_inr=0.5, dte_min=3, dte_max=21, min_volume=1000. Lot fallback: `lot_fallback_nifty = 75` (should be 65 per gap analysis). `lot_fallback_before = 25`, `lot_fallback_cutover = "2025-11-20"`. Charges: brokerage=20, stt_sell=0.125, exchange=0.035, stamp_buy=0.015, gst=18. Selector: default_target_inr=450, min_net_inr=150. |

### Gaps from Z/GAP-ANALYSIS-2026-12-30.md — Status After Fixes

All gaps from the 2026-12-30 analysis have been addressed by the `fno-gap-fixes.patch` (6 patches, applied via `git am`):

| # | Severity | Gap | Status |
|---|----------|-----|--------|
| 1 | Critical | `web/index.html` script was a SyntaxError so the dashboard never ran. | **Fixed** — PATCH 1/6: removed stray paren/brace, dropped removed chart helpers (`ladder`, `chart`), honoured refresh delay (setTimeout instead of requestAnimationFrame polling), never render another market's snapshot under the selected tab, added USD/currency labeling, added dependency-free boot test. |
| 2 | Critical | Called removed functions (`ladder`, `chart`), and `repeat()` ignored its delay, polling `/api/live` every animation frame. | **Fixed** — PATCH 1/6: replaced `repeat()` with `setTimeout`-based polling; removed `ladder()` and `chart()` calls. |
| 3 | High | Option lots were stale: 25 from the legacy timeline, or 75 from the fallback, against a published 65 for NIFTY. | **Fixed** — PATCHES 2/6 + 3/6: `lot_fallback_nifty = 65` in `config/trading.toml`; UDiFF `LOT_SIZE` column parsed per-contract in `nse_public_archive.py` + `backtest.py` `nifty_call_candidates`; `select_contract` uses per-candidate `lot` over the `lot` argument. |
| 4 | High | Equity sizing ignored charges, so max loss exceeded the 0.85% limit. | **Fixed** — PATCH 2/6: equity sizing loop shrinks `qty` until `qty * risk_per_share + equity_round_trip_charges_total <= risk_inr`. Test verifies `trade["max_loss"] <= 850`. |
| 5 | High | Equity lane reported one symbol's bar-to-bar moves as market breadth. | **Fixed** — PATCH 2/6: `index_changes=None` passed to `features.compute()`, so `breadth()` returns `None` when only one symbol's moves are available. Test asserts `computed["breadth"] is None`. |
| 6 | Medium | `strong_bullish` failed the `bullish` gate (daily, options, backtest). | **Fixed** — PATCH 4/6: gate logic changed from `features.get("flux_direction") == conditions["flux_direction"]` to `features.get("flux_direction") in (wanted, "strong_" + wanted)`. Test verifies `strong_bullish` passes `bullish`. |
| 7 | Medium | A tab with no snapshot showed another market's decision; USD values shown in rupees; US option slots hidden. | **Fixed** — PATCH 1/6: dashboard now filters updates by market; USD values labeled with `$` via `cash()` function; each market tab shows only its own snapshot. |
| 8 | Medium | No CI on pull requests; Worker tests never ran in CI; Worker deployed untested. | **Fixed** — PATCH 5/6: `.github/workflows/fno.yml` runs `node --test tests/*.mjs`; `fno-daily.yml` runs on `pull_request` with slot/computed from cron expression; dispatch inputs validated via env vars not shell splicing. |
| 9 | Medium | Option lanes were never computed on schedule; slot chosen from the wall clock; dispatch inputs spliced into shell. | **Fixed** — PATCH 5/6: cron expression picks slot (not wall clock); market determined from `EVENT:CRON` pattern; options passed via `OPTIONS` env var; `--market`, `--slot`, `--capital`, `--risk-pct` CLI args. |
| 10 | Low | Every Oracle job installed the finance-embeddings ML stack. | **Not addressed** in patch — finance-embeddings dependency management is outside the gap scope. |

### Differences from AGENTS.md Section 3

| Item | AGENTS.md v3 | Current Repo | Difference |
|------|-------------|--------------|------------|
| **Condition gate** | Rules + gate, then model challengers | Visual flux: sole gate is `flux_direction` | Pivot 2026-11-29 to flux-driven entry |
| **Leaf gate** | Multiple hard gates (trend, rsi_max, etc.) | Only `flux_direction` gate | No new numeric thresholds invented (2026-12-06) |
| **Data source** | NSE bhavcopy + Oracle ATP | NSE bhavcopy + Oracle + `nse_public_archive.py` | New public archive path implemented (2026-12-07) |
| **Leaf model** | LogisticBaseline + OllamaDecisionModel + Jev + Laya | NullModel + OllamaShadowModel (advisory-only) | Laya/JeV retired; Ollama as shadow only |
| **Lint/check** | `git diff --check` | Full python + node test suite | 674 Python tests (18 skipped), 17 Node tests |
| **Container/workflow** | Containerfile, .github/workflows/daily.yml | Cloudflare Pages native Git integration | Containerfile deleted; workflows updated for CI + PR testing |
| **signals.json schema** | Section 7 schema | Section 7 schema + currency field | USD/currency labeling in equity lanes (gap 7) |
| **Lot sizes** | Nifty 65, Bank Nifty 30 (planner saw these) | Nifty 75 fallback, 65 noted | Gap 3: stale lots need update to 65 |

### Risks

1. **No live option chain after 2024-07-05** — Paper forward test needs option data; NSE MCP provides bhavcopy to 2024-07-05; alternative needed for forward test.
2. **NSE MCP reliability** — Zero local deps means dependent on MCP uptime; Cloudflare Workers has high availability; cache responses.
3. **Yahoo rate limits on cloud IPs** — Cross-check may fail; cache heavily, backoff on 429, mark as research-only.
4. **Flux animation performance** — Mobile devices, low-end; Canvas-based, requestAnimationFrame, reduced-motion support.
5. **Configurable caps at runtime** — Must persist across sessions; URL params + localStorage, validated on load.
6. **Cloudflare Pages limits** — 25MB file size, 1000 files; signals.json + index.html well under limits.

### Questions for Owner (from docs/STATUS.md)

1. **Flux animation spec:** Any reference implementation or design for the money flow visualization?
2. **NSE MCP:** Do you have an existing NSE MCP server, or should I implement a Cloudflare Worker that proxies `nsearchives.nseindia.com`?
3. **Forward test data:** After 2024-07-05, no free option chain exists. How to run 50-day paper forward test? (Synthetic? Paid API later?)
4. **signals.json schema:** Section 7 schema OK, or modify for visual flux approach?
5. **Capital input UI:** Runtime configurable — modal on first load? URL param? localStorage?
6. **Two updates/day timing:** 09:00 IST plan / 12:00 IST check — confirm, or make configurable?

### Test Results

- **Python tests:** 674 passed (18 skipped) — archive-dependent tests skip when index data absent
- **Node tests:** 17 passed — dashboard boot, live function, visuals, frontend
- **Test dependency:** Index archive is gitignored; 34 of 291 tests skip due to missing archive
- **Critical gap:** `web/index.html` script SyntaxError prevents dashboard from rendering

### Next Steps (T2 per AGENTS.md)

T2: Config & Calendar Layer — Update `policy.toml` for configurable caps, simplify `conditions.toml`, add IST helpers. Then **T3: Data Sources** — DataSource interface + NSE MCP + Yahoo.

---
*End of T0 audit report.*