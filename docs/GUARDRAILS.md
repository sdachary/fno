# Guardrails — Numeric Thresholds

Every threshold below is a research gate for paper trading. Owner approval is
required before any rupee live cap or live mode can be enabled.

## Mode

| Setting | Value | Meaning |
|---|---|---|
| `mode.status` | `paper` | Research mode; no real orders. |
| `mode.live_trading` | `false` | Live trading disabled. |
| `mode.order_placement` | `false` | Order placement disabled. |

## Instruments

- Underlyings: Nifty and Bank Nifty options.
- Direction: long calls and puts only.
- Missing data resolves to `NO_TRADE` — no position is taken.

## Evidence gates

| Gate | Value | Rationale |
|---|---|---|
| Minimum trading days | 50 | Enough to observe across regimes. |
| Minimum closed trades | 30 | Statistically meaningful sample. |

## Expectancy

| Gate | Value | Rationale |
|---|---|---|
| Net expectancy after all costs | Strictly greater than INR 0 | Covers brokerage, STT, exchange fees, GST, slippage. |

## Risk limits

| Gate | Value | Rationale |
|---|---|---|
| Maximum paper drawdown | 10 percent of paper capital | Preserves capital for continued testing. |
| Maximum risk per trade | 0.5 percent of paper capital | Small exposure per trade. |
| Maximum daily loss stop | 2 percent of paper capital | Caps single-day damage. |

## Reliability

| Gate | Value | Rationale |
|---|---|---|
| Missed or failed scheduled runs | Below 2 percent | System must run reliably. |
| Maximum rule violations | 0 | Any violation is a hard stop. |
| Owner override rate | report-only (100%) | Blended rate including honest skips. Reported for visibility, deliberately not capped. |
| Trades added with no signal | 10% of trading days | The only discretionary behaviour that is capped. At most 5 across a 50-day window. |

## Regime requirement

Results must hold in up, down, and sideways market regimes. Failing in any
single regime is a no-go.

## Two books, kept apart

Every suggestion is recorded whether or not it was taken, and every owner-taken
trade is recorded too — but they never mix.

- **System book:** the only evidence the gates may judge. `books.system_metrics`
  is the single sanctioned path into `evaluate_paper`, so a blended expectancy
  cannot be passed by accident.
- **Discretionary book:** what the owner actually did. Reported alongside the
  system book, never inside the gate math.

This separation is load-bearing. The gates require zero rule violations and
judge the system, while an owner override *is* a rule violation by definition.
Summing the books would measure "a human with override rights has an edge" while
appearing to measure "the system has an edge".

Each row is classified as `followed`, `skipped`, `added`, `different_contract`
or `aligned_no_trade`. Every owner override carries a reason code, because the
code decides the fix: `bad_setup` retunes a gate, `better_contract` fixes the
contract selector, `late_entry` is a timing fault, `data_doubt` is a pipeline
fault, and `gut_call` is a discipline problem rather than a logic problem. A
discretionary trade with no reason is rejected, not quietly kept.

Watch the `added` count: trades taken with no system signal at all. Each is
either a missed opportunity or uncontrolled risk, never a validated result.

### What is capped, and what is only reported

The blended override rate is **reported, never capped**. Capping it would
penalise caution: to protect a score, the owner would start taking setups they
distrust. That does not corrupt the system book — a taken suggestion is recorded
accurately either way — but it destroys the honest `skipped` rows, which are the
rows that expose false positives. Gaming the metric would cost you the dataset.

So the only capped behaviour is `added`: trades taken with no system signal,
counted as a percentage of trading days. 10% means at most 5 across a 50-day
window — tight enough to catch the system becoming decorative, loose enough not
to block learning while the gates are still unproven. Honest skips and
different-contract picks are reported only.

## Config versioning

Every row carries the `config_version` that produced it, and
`evaluate_config_segmentation` refuses a window spanning more than one version.
Either the window restarts, or the result is reported segmented and judged
segment by segment.

This is what makes learning from mistakes safe. Reviewing failures and then
changing the conditions that produced them, on the same window being validated,
makes the evidence self-referencing — so the change is surfaced instead of
absorbed, and new conditions are always tested on later data.

## Live approval

- **This repository cannot approve or execute live trading; any future live
  system would require a separate reviewed change after go/no-go.**
- No live rupee cap is set; the owner must still supply and approve one.
- Live execution does not exist in this codebase.
- Even a policy that looks fully enabled with a positive cap must still fail
  because this repository is paper-only.

## Owner sign-off still required

The owner must review all paper results against every gate and provide a
concrete total-loss rupee cap. Do not enable the live flags in this repository.
A separate, reviewed implementation and deployment would be required before any
live approval could return `true`.
