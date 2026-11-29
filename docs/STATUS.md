# Audit Status — fno (Options Signals Research)

**Date:** 2026-11-29
**Auditor:** opencode (T0 audit)

---

## File-by-File Table

| File | Status | Notes |
|------|--------|-------|
| `src/fno/nse.py` | **Implemented** | Complete fetcher with manifest, gap classification, lot-size derivation, expiry calendar. All 869 sessions collected, 0 recoverable gaps. |
| `src/fno/fyers.py` | **Implemented** | Read-only client with injectable transport, proper error handling (raises on non-ok), custom User-Agent for Cloudflare bypass. Verified live 2026-11-02. |
| `src/fno/fyers_archive.py` | **Implemented** | Rebuilds expired-contract daily archive from Fyers (2024-11-02 onward). Quota-aware, resumable, writes engine-compatible pickle + manifest. |
| `src/fno/features.py` | **Implemented** | 10 features: trend, RSI, MACD, ATR%, volume_ratio, breadth, PCR, OI change, DTE. All return `None` on insufficient data (fail-closed). |
| `src/fno/gates.py` | **Implemented** | Evaluates 13 gate types from `config/conditions.toml`. Fail-closed: missing data → NO_TRADE, unknown gate → error, unlisted required feature → NO_TRADE. |
| `src/fno/contract.py` | **Implemented** | Selects one contract by risk budget (max_loss_inr), liquidity (volume), affordability. Raises `NoViableContract` with per-filter counts. |
| `src/fno/ledger.py` | **Implemented** | Realistic fills (ask + slippage / bid - slippage), itemised charges, lot-size resolved from timeline, `max_loss_inr` as risk figure. |
| `src/fno/guardrails.py` | **Implemented** | Policy validation (hard ceilings), paper evaluation (evidence, expectancy, risk, reliability, regimes), live approval (always false). |
| `src/fno/books.py` | **Implemented** | Two books (system + discretionary), validation, divergence classification (followed/skipped/added/different_contract/aligned_no_trade), config segmentation check. |
| `src/fno/backtest.py` | **Implemented** | Rules-only walk-forward on frozen split (train/val/test). Spread sweep, random-entry control, multi-day hold, feature/gate parity tests. |
| `src/fno/labels.py` | **Implemented** | Builds forward-return labels at horizons 1/3/5 for sessions where gate passes + contract selected. Stop-first vs target-first. |
| `src/fno/models.py` | **Implemented** | `DecisionModel` interface, `NullModel`, `LogisticBaseline` (sklearn optional), `OllamaDecisionModel` (HTTP, fail-closed). JSONL call logging. |
| `src/fno/gonogo.py` | **Implemented** | Brier score, reliability curve, random-entry control. `evaluate_go_no_go` on label set. Gates model line before Fyers spend. |
| `src/fno/panel.py` | **Implemented** | Four-section page: divergence panel, contract card (trade/no-trade/undecided), ledger, model comparison. Self-contained HTML, no scripts. |
| `src/fno/daily_job.py` | **Implemented** | Orchestrates: policy check → data load → features → gate → contract → book append → page render. Exit codes: 0 published, 1 refused, 2 undecided. |
| `src/fno/spread.py` | **Implemented** | Credit spread settlement (call/put), selection by net credit, max-loss bounded, reprice stress test. |
| `src/fno/stock_scanner.py` | **Stubs only** | Placeholder for future equity universe scanning. Not used. |
| `src/fno/__init__.py` | **Empty** | Package marker. |
| `config/policy.toml` | **Implemented** | All gates codified with ceilings. Paper capital INR 1,00,000. Per-trade 0.85%, daily 2.55%, drawdown 10%. Live approval fails closed. |
| `config/conditions.toml` | **Starter defaults** | Phase 2 conservative defaults. `config_version = "phase2-starter-v1"`. Event/timing/breadth/PCR gates commented (no archive source). |
| `Containerfile` | **Implemented** | Python 3.12-slim, stdlib only, volume for `/app/data`, CMD runs `daily_job.py --fetch`. |
| `run-local.sh` | **Implemented** | `build|daily|page|stop` via podman/docker. SELinux `:z` bind mounts. Loopback-only page server. |
| Tests (`tests/`) | **388 pass, 1 skipped** | Comprehensive: backtest parity, costs, refusals, multi-day hold, spread, books, panel, guardrails, gonogo, labels, features, NSE, Fyers. No network in tests. |

---

## What Differs from AGENTS.md Section 3 (Intended Architecture)

| Item | Spec (Section 3) | Actual | Gap |
|------|------------------|--------|-----|
| **DataSource interface** | `src/datasources/base.py` with `DataSource` abstract class | Not present. `nse.py` and `fyers.py` are independent modules with different APIs. | **Missing** — no common interface for backtest/live swap. |
| **YahooIndexSource** | Research-only, cached, backoff on 429 | Not implemented. | **Missing** — cross-check source absent. |
| **FyersSource as DataSource** | Live option chain + intraday | `fyers.py` exists but not wrapped as a DataSource; daily job uses NSE bhavcopy only (ends 2024-07-05). | **Partial** — client ready, pipeline not wired. |
| **signals.json output** | Schema in Section 7, two updates/day | Not implemented. Daily job renders HTML page via `panel.py` instead. | **Missing** — different output format. |
| **Cloudflare Pages deploy** | Static page behind Access | `run-local.sh` serves locally; no Pages project, no Access config. | **Missing** |
| **GitHub Actions workflow** | `schedule:` commented out, `workflow_dispatch` for slot | No `.github/workflows/` directory. | **Missing** |
| **Container workflow** | Scheduled job + page serve | `run-local.sh` has both but not in CI. | **Missing** |
| **Decision pipeline order** | Features → Gate → View → Edge test → Contract → Sizing → Risk | Implemented in `daily_job.py` but `edge_test` (expected move > cost multiple) is not a separate step — folded into contract selection via `target_inr` vs `max_loss_inr`. | **Partial** |
| **Champion/Challenger models** | Rules champion, baseline + Laya + Jev challengers in shadow mode | `LogisticBaseline` and `OllamaDecisionModel` exist, but no shadow-mode runner in daily job. `model_comparison` in panel expects pre-computed entries. | **Partial** |
| **Paper fills** | Buy at ask+slippage, sell at bid-slippage, all charges | Implemented in `ledger.settle`. | **Matches** |
| **Append-only ledger** | Never edit past trades | `books.py` validation enforces; `daily_job.py` appends to `book.jsonl`. | **Matches** |

---

## Plan Items Provably Done (with evidence)

| Plan Item | Evidence |
|-----------|----------|
| Phase 0: Private repo, no payment method | `README.md` status; repo is private |
| Phase 0: Paper guardrails in policy.toml + code | `config/policy.toml` + `guardrails.py` validate_policy/evaluate_paper |
| Phase 0: Live approval fails closed | `guardrails.evaluate_live_approval` returns False unconditionally |
| Phase 1: NSE bhavcopy fetcher | `nse.py` — 869 sessions, 0 gaps, manifest append-only |
| Phase 1: Lot sizes derived from archive | `nse.lot_size_timeline` — 4 regimes for NIFTY, 2 for BANKNIFTY |
| Phase 1: Expiry calendar from bhavcopy | `nse.expiry_calendar` — 203 distinct NIFTY expiries |
| Phase 1: Gap classification (weekend/holiday/unpublished/gap) | `nse.classify_gaps` — 0 recoverable gaps |
| Phase 2: Features (10) with None on missing data | `features.compute` — all 10, tests for None propagation |
| Phase 2: Condition gate from config | `gates.evaluate_or_raise` — 13 gate types, fail-closed |
| Phase 3: Backtest with frozen split | `backtest.SPLIT` — train/val/test dates fixed before results |
| Phase 3: Spread sweep (assumption visible) | `backtest.sweep_spread` — runs same window across spreads |
| Phase 3: Random-entry control | `backtest.random_baseline` — seeded, bypasses gate only |
| Phase 3: Multi-day hold experiment | `backtest.run_backtest` with `max_hold_sessions` |
| Phase 4: Label set builder | `labels.build_labels` — h1/h3/h5, stop-first labels |
| Phase 4: Go/No-Go (Brier + random control) | `gonogo.evaluate_go_no_go` — must beat random entry |
| Phase 5: DecisionModel interface + logging | `models.DecisionModel` + `_log_call` → `logs/model_calls.jsonl` |
| Phase 5: Null + Logistic + Ollama providers | All three implemented, fail-closed on missing deps/keys |
| Phase 7: Page sections (divergence, contract, ledger, model) | `panel.py` — all four, self-contained HTML |
| Phase 7: Two books kept apart | `books.py` — system book only for gates, discretionary reported only |
| Phase 9: Daily job orchestration | `daily_job.py` — policy → data → features → gate → contract → book → page |
| Phase 10: Containerfile (stdlib only) | `Containerfile` — python:3.12-slim, no pip install |

---

## Risks

| Risk | Impact | Mitigation in Code |
|------|--------|-------------------|
| **Fyers access token expires daily at 06:30 IST; refresh API disabled** | Daily job fails after 06:30 unless owner re-logins and updates `FYERS_ACCESS_TOKEN` in sops | `fyers.py` raises on missing token; `build_fyers_cache.py` fails closed with clear message |
| **Fyers quota: 5,000 req/day** | Archive rebuild (~500 sessions × ~60 contracts = 30,000 req) takes 6+ days | `fyers_archive.py` splits across days, resumes via manifest |
| **No live option chain after 2024-07-05 without Fyers** | Paper forward test (50 days) cannot run on free data | Documented in `PHASE-0.md`; Fyers is load-bearing |
| **~80-session gap (2024-07-06 → 2024-10-31)** | No option chain data for this window in union of sources | `FYERS-FACTS.md` documents it; Fyers intraday reaches further but capped at 10 req/day |
| **Owner has not supplied personal entry conditions** | Running on conservative starter defaults (`phase2-starter-v1`) | Conditions commented with "no archive source"; `config_version` gates mid-window changes |
| **No DataSource interface** | Backtest uses NSE directly; live would need Fyers swap | `nse.py` and `fyers.py` have different APIs — would need adapter |
| **No GitHub Actions workflow** | Cannot run scheduled paper trading | `run-local.sh` works locally; CI not configured |
| **No signals.json output** | Page renders HTML but schema in Section 7 not produced | `daily_job.py` uses `panel.write_page` instead |

---

## Questions for Owner

1. **Conditions:** The starter conditions (`phase2-starter-v1`) are conservative defaults. When will you supply personal entry conditions (event_day calendar, earliest/latest entry times, breadth/PCR thresholds)? These need a new `config_version` bump.

2. **Fyers credentials:** The daily job requires `FYERS_ACCESS_TOKEN` (daily login) and `FYERS_CLIENT_ID`/`SECRET_ID`/`REDIRECT_URI`/`PIN` in `Work/.secrets/sops/fyers.env`. Is the non-trading app created and credentials stored?

3. **signals.json vs HTML page:** Section 7 specifies `signals.json` schema for the page. Current code renders HTML via `panel.py`. Do you want both, or should `daily_job.py` also emit `signals.json`?

4. **Cloudflare Pages + Access:** The private page needs a Pages project behind Access. Do you have the Cloudflare account ready?

5. **GitHub Actions:** The Containerfile and `run-local.sh` are ready. Should I create `.github/workflows/daily.yml` with `schedule:` commented out and `workflow_dispatch` for plan/check slots?

6. **YahooIndexSource:** Section 3 lists it as a cross-check source (research-only). Do you want it implemented, or is Fyers sufficient?

7. **Model artifacts:** `LogisticBaseline` expects a pickled sklearn model at `models/logistic_baseline.pkl`. Will you train it offline from the label set, or should the repo include a training script?

8. **Ollama/Jev gateway:** `OllamaDecisionModel` targets a local `/v1/systemone` endpoint. Is this running, or should the model line wait for Jev hosted API?

9. **Paper capital:** Currently INR 1,00,000 in `policy.toml`. Section 3 says this must stay fixed for a counted window. Confirm this is the final value for the 50-day forward test.

10. **Total-loss rupee cap:** `policy.toml` has `default_total_loss_rupee_cap = 30000.0` (30% of capital). Is this the owner-approved number, or does it need adjustment?

---

## Next Task

**T1: Review upstream (day-trader-skill)** — Clone to `/tmp/dts`, read timemachine/budget/risk/exit/entry modules and tests, write `docs/upstream-review.md`. **Stop and wait for owner to read it before T2.**

---

## Summary

The codebase is **substantially complete for Phases 0–5** (data, features, gates, backtest, labels, models, guardrails, books, page). The main gaps are **infrastructure** (GitHub Actions, Cloudflare Pages, signals.json output) and **live data wiring** (Fyers as DataSource, Yahoo cross-check). The paper-trading pipeline is functional end-to-end on the NSE bhavcopy archive (2021-01-01 to 2024-07-05).

All 388 tests pass. No network calls in tests. Fail-closed design is consistent throughout.