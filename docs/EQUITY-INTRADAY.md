# Non-options intraday equity paper lab

**Issue:** KAN-371  
**Status:** paper only; live signal generation is disabled  
**Config:** `config/equity_intraday.toml`

This is a separate cash-equity research path. It does not alter the option
champion, the option paper book, or the Jev shadow plan. There is no broker
order, modify, cancel, execution flag, or live-order path.

## Audited interpretations

The owner brief left several implementation details open. They are explicit in
config rather than hidden in code:

| Question | Resolution | Why |
|---|---|---|
| Turnover lookback | 20 completed trading sessions | A standard liquidity window; the MCP's daily `totalTradedValue` can support it once the universe exists. |
| Opening range | First 15 minutes, three complete 5-minute candles | Keeps the range independent of when the first feed row arrives. |
| Structural versus ATR stop | Use a valid structural stop when it is within the 0.6% cap; otherwise use the one-ATR fallback, also capped; refuse if neither fits | The loss cap is never widened to preserve a preferred stop. |
| Short inventory | Shorts stay disabled until broker inventory is explicitly supported | An intraday short cannot be treated as an ordinary long with a reversed sign. The engine supports the rule shape, but the shipped paper configuration allows longs only. |
| Equity charges | Brokerage zero; STT 0.1% on sell; exchange 0.00297%; SEBI 0.0001%; stamp 0.015% on buy; GST 18%; two basis points extra slippage | Explicit paper assumptions, not broker facts. Contract notes must replace them before any future live consideration. |
| Loss streak | Two **consecutive** losses stop the session; a non-loss resets the streak | Makes the owner's stop rule deterministic. The streak is session-scoped and is updated only by the recorded closed-trade transition. |
| Paper window | At least 90 calendar days | "Three months" is not silently converted into an invented number of trading sessions. The separate 30-closed-trade floor remains. |
| Share count | At least two risk-sized shares | The required half-at-1.5R plus remainder exit needs both portions to exist. |

Two further conservative interpretations are isolated in config: "near INR 1
lakh" means +/-20%, and a fourth Nifty VWAP crossing is excessive. The INR 250
loss budget is always hard. A position is never enlarged merely to reach the
notional target; when the two constraints cannot both be met, the risk-sized
quantity wins and the page reports that the notional target was not met.

## Eligibility

A morning name must appear in the session-dated constituent snapshot for
Nifty 50 or Nifty Next 50. The snapshot must contain exactly 50 unique members
for each index before the scanner can claim universe coverage. The candidate's
symbol and index label must both match that snapshot. Every name must also
have all of the following known:

- average traded value over exactly 20 completed sessions of at least INR 200 crore;
- bid/ask spread below 0.05%;
- 5-minute ATR from 0.4% to 1.2%;
- opening gap from 0.5% to 3%;
- a known catalyst;
- a timestamped bid/ask quote (a quote without a time, or one older than
  the declared ten-minute signal window, is unavailable);
- pre-open volume and relative volume;
- F&O ban status, circuit proximity, and same-day-results status.

Same-day results are excluded unless the result is the known catalyst. Passing
names are ranked by gap, pre-open volume, and relative volume in that order;
the first ten are retained and at most three may be traded.

Missing values are **unavailable**, never zero and never a pass. A result that
cannot be checked is a rejection, not an exemption.

## Setups and exits

**Setup A:** a complete five-minute candle closes beyond the opening range;
price, VWAP, EMA9 and EMA21 are strictly aligned in the trade direction
(`close > VWAP > EMA9 > EMA21` for a long, reversed for a short); breakout volume
is at least 1.5 times the average of the prior ten candles; Nifty is on the
matching side of its VWAP. Setup cutoffs apply to the timestamp of the quote
used for the paper entry, not only to the historical candle that created the
setup.

**Setup B:** price pulls back into both VWAP and EMA21 and prints a rejection
candle before 14:00 IST; Nifty is on the matching side of its VWAP.

**Exit:** the stop is structural or ATR-based and capped at 0.6%. The paper
exit evaluator consumes only complete five-minute bars. It assumes the stop
was hit first when a bar touches both the stop and target, exits half at 1.5R,
moves the remainder to breakeven, then uses the 2R target or an EMA9 trail.
Everything is flat by 15:10 IST. Entries stop at 14:45 IST.

The paper target is raised when necessary so the **actual** half-at-1.5R plus
remainder-at-target exit retains at least 2R of net reward after all configured
charges. The search is capped at 10% from entry; a signal is refused when net
2R cannot be reached inside that cap. With a tight stop and the configured
turnover charges, that target can sit materially beyond a price-only 2R; this
is deliberate rather than an optimistic fill or a hidden relaxation of the net
reward/risk gate.

## Risk limits

- INR 250 planned loss per trade on INR 50,000 capital;
- at most three trades per day;
- stop after two consecutive losses; a non-loss resets the streak;
- stop at daily P&L of -INR 500 or +INR 500;
- stop at weekly P&L of -INR 1,500;
- no averaging down;
- no same-side re-entry for 15 minutes, measured from the actual paper
  entry/exit timestamps;
- no new entry after 14:45 IST.

The positive INR 500 daily amount is a ceiling, not a target or quota. Paper
fills and closes are explicit state transitions: a fill increments the daily
trade count and reserves the symbol, while a close updates P&L, the loss
streak and the cooldown. Invalid counters or P&L are unavailable, never zero.
Shorts additionally require symbol-level broker inventory covering the whole
planned quantity; the shipped configuration keeps them disabled.

## Official NSE MCP data audit

The official MCP inventories were checked on 13-Dec-2026.

### Available and useful

- `cm_get_index_quote`: Nifty 50, Nifty Next 50, and India VIX level/change;
- `cm_get_stock_quote`: a named stock's open, high, low, previous close, LTP,
  volume, and traded value;
- `cm_get_market_wrap` and `cm_get_live_indices`: market context;
- the historical bhavcopy MCP: daily stock OHLCV including
  `totalTradedValue`, corporate actions, and bulk quotes.

### Missing and therefore blocking

The official MCP does **not** expose a complete Nifty 50/Nifty Next 50
constituent feed, the 20-session turnover series, true 5-minute stock candles,
bid/ask quotes, per-stock pre-open volume, relative volume, verified catalysts,
F&O ban status, circuit limits/proximity, a results calendar, a macro-event
calendar, or an expiry calendar.

`cm_get_live_gainers` is not a constituent feed and must not be used as one.

Because several required inputs are absent, the official adapter can publish
index/VIX diagnostics but cannot produce a legitimate equity paper trade. The
adapter reports those missing fields and live generation remains disabled. The
strategy must fail closed until a source for each required field exists.
