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
| Maximum missed or failed scheduled runs | 2 percent | System must run reliably. |
| Maximum rule violations | 0 | Any violation is a hard stop. |

## Regime requirement

Results must hold in up, down, and sideways market regimes. Failing in any
single regime is a no-go.

## Live approval

- **This repository cannot approve or execute live trading; any future live
  system would require a separate reviewed change after go/no-go.**
- No live rupee cap is set.
- Live execution does not exist in this codebase.
- Even a policy that looks fully enabled with a positive cap must still fail
  because live order-placement is disabled.

## Owner sign-off required

Before enabling live mode or any rupee live cap, the project owner must:

1. Review all paper-trading results against every gate above.
2. Explicitly set `mode.live_trading = true` and `mode.order_placement = true`.
3. Set `live.default_total_loss_rupee_cap` to a concrete rupee amount.
4. Confirm `live.owner_approval_required = true`.

Until all four conditions are met, any live approval call returns `false`.