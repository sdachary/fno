# AGENTS.md: Options Signals (Nifty / Bank Nifty), R&D

You are OpenCode working in a private repo. **Your first job is to audit the codebase, not to write code.**
Do the tasks in section 6 in order. After T0 and T1, stop and report. Do not assume the repo still matches section 3: read it.

## 1. Project in one paragraph

Private, two-person research project (owner: Deepak, plus one friend). It produces daily paper-trading
suggestions for **long Nifty (weekly expiry) and Bank Nifty (monthly expiry) options**, shown on a private
web page with two updates a day (placeholders: 09:00 plan, 12:00 check, IST). R&D runs for roughly 3-4 months
with **no real money**, then a go/no-go decided by gates written in advance. Hypothetical capital is
₹1,00,000. The owner's "₹250/day" is an aspiration, not a gate. This is research, not investment advice.

## 2. Hard rules

1. **Paper trading only.** Write no code that places, modifies or cancels real orders. No broker order endpoints, no
   "execute" flag, no live-order stubs. Live trading needs a new, explicit instruction from the owner in a new file.
2. **Fail closed.** Missing data, missing config, or a null threshold means `NO_TRADE` with a reason.
3. **Do not invent trading parameters.** Thresholds go in `config/*.toml` as omitted/empty keys with `# TODO(owner)`.
   A rule whose value is null is "unconfigured": the gate returns `NO_TRADE` with reason `unconfigured: <rule>`.
4. **Secrets** come from environment variables only. Never commit `.env`; never log tokens.
5. **One code path** for backtest and live: same feature, gate, sizing and cost functions.
6. **Append-only ledger.** Never edit or delete past paper trades or signals; corrections are new rows.
7. **Tests are offline.** Use small fixtures. No network calls in tests.
8. **Small commits**, one task each, message `T<n>: <what>`. Branch per task if the owner uses PRs.
9. **Do not tick progress** in `docs/signals-plan.md` unless you can point to the commit or test that proves it.
10. **Ask, do not guess.** Put open questions in `docs/STATUS.md` under "Questions for owner".
11. Keep dependencies minimal. Python 3.12. Standard library first; pandas/pyarrow/pyyaml are already in use.

## 3. Intended architecture (decided; verify against the code)

- **Runner:** GitHub Actions with stateless Oracle-backed state (book/manifests/index cache in Oracle ATP); no persistent runner state. Access via Cloudflare Pages behind Cloudflare Access.
  The scheduled workflow stays **disabled** (`schedule:` commented out) until the owner enables it.
- **Data:** NSE bhavcopy for end-of-day history (free, formats change; cache raw files, never overwrite them).
  Option-chain history comes from the NSE bhavcopy archive stored in Oracle; there is no broker source.
  Optional research-only source: Yahoo index candles for `^NSEI` / `^NSEBANK` (unofficial, may rate-limit cloud IPs; cache heavily).
- **Interface:** `DataSource` in `src/datasources/base.py`. Backtest and live use the same interface.
- **Decision pipeline, in this order:**
  1. Features (trend, RSI, MACD, ATR%, volume ratio, breadth, OI/PCR, IV level, days to expiry).
  2. **Condition gate** from `config/conditions.toml`. Default outcome is `NO_TRADE`.
  3. **Underlying view** (bullish / neutral / bearish) from the champion rules; models run as challengers.
  4. **Edge test:** expected favourable move in premium terms must exceed round-trip costs times a configured multiple, else `NO_TRADE`.
  5. **Contract selector** (deterministic; models never pick strikes): expiry, strike, entry, stop, target, time stop.
  6. **Sizing by max loss:** `lots = floor(max_loss_inr / (lot_size * (entry - stop_premium)))`. If lots < 1 or the cost exceeds capital, `NO_TRADE`.
  7. **Risk check:** PASS or BLOCK with a reason (daily loss limit, trades per day, reward:risk, entry window, event days).
- **Models** (`src/models/`): one `DecisionModel` interface. Every call logs input hash, output, latency and model version to `logs/model_calls.jsonl`.
  - Champion: rules + gate. Baseline: gradient boosting or logistic regression (trained offline, artifact loaded on CPU).
  - Challengers in **shadow mode** (logged, never change the signal): Laya (ONNX on CPU) and Jev (hosted API via a gateway;
    key from env; skip cleanly if unset). Nex-N2.5-mini is **not** a decision model (35B agentic model); at most an optional explainer later.
  - Promotion rule (numbers set by the owner in `config/policy.toml`): a challenger replaces or filters the champion only if it beats it
    on calibration (Brier score) and on net paper P&L after costs over the forward period.
- **Paper fills:** buy at ask plus slippage, sell at bid minus slippage, all charges, correct lot size for the date.
- **Output:** `signals.json` (schema in section 7) plus the paper ledger, published to a private static page
  (Cloudflare Pages behind Access). The page shows each day's two updates side by side, a "No trade" state, the contract card, the ledger, and a model comparison.
**Owner decisions:** 2026-11-29 pivot to a visual flux market status instead of legacy rule-based conditions. 2026-12-06 refinement: the sole entry gate is `flux_direction`, derived from the momentum/bias thresholds already in `config/conditions.toml` — no new numeric thresholds were invented. A non-bullish flux returns `NO_TRADE (flux_direction)` with a reason.

- Update times are config, not code. Do not tune them by scanning every window: test only pre-declared candidate windows.

## 4. Facts the planner reported but you must verify

Write each verified fact, with its source and date checked, to `docs/facts.md`. Until verified, read values from config and fail closed.

- Lot sizes (the planner saw Nifty 65, Bank Nifty 30; NSE has changed these several times, so store effective-dated).
- Expiry rules (Nifty weekly; Bank Nifty monthly, last Tuesday), plus NSE holiday calendars.
- Bhavcopy format and URLs. A June 2026 circular reportedly phases out older formats from 12 Oct 2026.
- Current charge rates: brokerage (broker-dependent), STT on option sell premium, exchange fees, GST, stamp duty.
- Whether Yahoo returns about 60 days of 5-minute bars for `^NSEI` and `^NSEBANK`, and whether it blocks GitHub-hosted runners.

## 5. Upstream reference: `Jakeschincariol/day-trader-skill`

A public MIT-licensed pack of 11 Claude skills (plain stdlib Python tools plus `SKILL.md` files) for **US** day trading.
Free public data (Yahoo, Nasdaq Trader, SEC EDGAR, House Clerk), Alpaca for orders, paper by default, **no options support**.
The planner read only its README, not its code, so every statement below is a claim to check in T1.

**Use as a donor of ideas and code, not as a dependency. Do not vendor it wholesale.**

| Upstream piece | Plan |
|---|---|
| Pipeline convention: stages read and write JSON artifacts (`plan.json`, `orders.json`) in a working folder | Adopt the pattern; our folder is `runs/<date>/` |
| `trader-timemachine` (bootstrap 10,000 replays from the last ~59 sessions of 5-minute bars, plus a replay of every past day the setup fired) | Adapt to Nifty / Bank Nifty underlying, IST session 09:15-15:30. Label premium results "approximation"; the paper ledger is the real test |
| `trader-budget/size.py` (size to max loss per trade) and `trader-risk/check.py` (PASS/BLOCK) | Adapt to option lots, lot size and premium stops |
| `trader-exit/exit.py` (stop, target in R multiples, flat by a time) | Adapt to premium stops, time stop and expiry-day handling |
| Offline fixture-based tests | Copy the approach |
| Scanner (US universe), news and analyst (SEC), Pelosi, Alpaca broker, alerts | **Skip.** US-specific, or violates rule 1 |

If you copy or adapt any file: keep the MIT copyright notice, store the upstream `LICENSE` in `third_party/day-trader-skill/`,
add a header comment naming the source file, and record it in `third_party/NOTICE.md`.

## 6. Tasks

**T0. Audit (no code changes).** Read this file, `README.md`, `docs/signals-plan.md`, the full tree, config files and tests. Run the test suite if one exists.
Write `docs/STATUS.md`: a file-by-file table (implemented / stub / missing), what differs from section 3, which plan items are provably done, risks, and "Questions for owner".
*Done when* `docs/STATUS.md` is committed. Then report a short summary.

**T1. Review upstream (no copying).** `git clone --depth 1 https://github.com/Jakeschincariol/day-trader-skill /tmp/dts` (outside the repo).
Read every Python file in timemachine, budget, risk, exit and entry, and the tests layout. Write `docs/upstream-review.md`: per module, purpose,
artifact JSON shapes, network hosts contacted, files written, US-specific assumptions to remove, and a reuse verdict. Flag anything surprising
(telemetry, subprocess or eval use, writes outside its working folder, obfuscation). Do not run upstream tools against live endpoints beyond a single check.
*Done when* the review is committed. **Stop and wait for the owner to read it before T2.**

**T2. Config and calendar layer.** Loaders and schema validation for `lot_sizes`, `holidays`, `conditions`, `gates`. Effective-dated lot-size lookup.
Trading-day and expiry helpers using only rules recorded in `docs/facts.md`. IST timezone helpers.
*Done when* tests cover null handling (fail closed), date-effective lookups and holidays.

**T3. Data sources.** A `Candle` schema with timezone-aware timestamps. `BhavcopySource` (download with retries, raw cache, parquet, tolerant parsing of format changes).
`YahooIndexSource` for the two indices, research-only, cached, with backoff on HTTP 429. A data-quality module (gaps, duplicates, missing strikes). No broker data source exists.
*Done when* tests pass on small fixtures and no network is used in tests.

**T4. Features and condition gate.** Implement features and the gate from config. Output is a per-rule pass/fail list plus an overall result with reasons.
*Done when* every rule has a unit test and null or missing inputs give `NO_TRADE`.

**T5. Backtest harness and costs.** A cost model (all charges, slippage) with rates from config. Rules-only baseline, random-entry baseline, walk-forward train / validation / frozen test split from config.
Report net expectancy, hit rate, max drawdown and worst losing streak. The live path must call the same functions.
*Done when* a reproducible backtest runs from the command line on fixtures and the frozen test window is never read during tuning.

**T6. Time machine adaptation.** Port the replay and bootstrap idea to the index underlying, seeded and reproducible. Report odds of target before stop before the time stop.
*Done when* it is deterministic for a seed and clearly labels premium estimates as approximate.

**T7. Contract selector, sizing and risk.** Implement section 3 steps 4-7 from config. Lots are integers; the max loss is computed at the premium stop.
*Done when* tests cover "no contract fits the risk budget", expiry-day rules and every BLOCK reason.

**T8. Models.** The `DecisionModel` interface, JSONL call logging, a baseline model trained offline with its artifact loaded on CPU,
and a local Ollama adapter (`POST /v1/systemone`, models nimble/tev1). Laya (MLX) and hosted Jev are retired; no keys means a skipped adapter, not an error.
*Done when* a run with no keys still completes and logs the champion and the baseline.

**T9. Outputs and page.** Write `signals.json` (section 7) and the append-only paper ledger. Build `site/index.html` reading `signals.json`:
two updates per day side by side, "Not published yet" for a missing slot, "No trade" state, contract card, ledger, model comparison.
Dark and light themes; mobile-first; no external scripts. Do not add any login code; access control is handled by Cloudflare Access.
*Done when* the page renders from a fixture `signals.json` and handles empty and partial days.

**T10. Container and workflow.** Update `Containerfile` and `.github/workflows/daily.yml`: holiday skip, retries, secrets from GitHub Secrets,
`schedule:` still commented out, and a `workflow_dispatch` input for the slot (plan or check).
*Done when* a manual dispatch with fixtures completes in CI and nothing is scheduled.

## 7. Target `signals.json` schema

```json
{
  "generated_at": "2026-10-27T09:00:12+05:30",
  "instrument": "NIFTY",
  "days": [
    {
      "date": "2026-10-27",
      "session_move_pct": null,
      "updates": [
        {
          "slot": "09:00",
          "title": "Pre-market plan",
          "basis": "Built from the previous close",
          "decision": "bullish | neutral | bearish | no_trade",
          "label": "Bullish bias",
          "champion": "rules",
          "model_confidence": { "baseline": 0.0, "laya": null, "jev": null },
          "change_since_prev": null,
          "indicators": [["Trend", "..."], ["RSI 14", "..."]],
          "reasons": ["..."],
          "risk_flags": ["..."],
          "gate": [{ "rule": "no_entry_before", "pass": true, "detail": "..." }],
          "contract": {
            "expiry": "", "strike": 0, "type": "CE | PE",
            "entry": 0, "stop": 0, "target": 0, "time_stop": "15:15",
            "lots": 0, "max_loss_inr": 0
          },
          "no_trade_reason": null
        }
      ]
    }
  ]
}
```

`contract` is null when `decision` is `no_trade`. Model confidence is the model's confidence in its own choice, not a market probability; the page must say so.

## 8. Reporting

After each task: what changed (files), tests run and results, anything you could not verify, and the next task. If something in this file conflicts with
what you find in the repo, say so and stop rather than choosing silently.
