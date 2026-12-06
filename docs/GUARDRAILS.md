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

## Sizing at INR 1,00,000

Paper capital is INR 1,00,000 (raised from 40,000 on 2026-09-26) and the limits
are sized from **measured** NSE liquidity, not assumption. From the 05-Jul-2024 bhavcopy, median daily
volume by lot cost:

| Lot cost | NIFTY (lot 25) % of strikes | NIFTY median volume | BANKNIFTY (lot 15) % of strikes | BANKNIFTY median volume |
|---|---|---|---|---|
| INR 0-200 | 11.0% | **9,224** | 9.7% | **3,914** |
| **INR 200-450** | **4.6%** | **1,033** | **3.7%** | **304** |
| INR 450-1,000 | 5.6% | 36 | 4.6% | 44 |
| INR 1,000-2,000 | 5.5% | 40 | 3.9% | 492 |
| INR 2,000+ | 73.3% | 0 | 78.2% | 0 |

The lot sizes are **derived, not assumed**: NSE publishes traded value for every
row, so the lot size is recoverable from the file itself
(`lot = VAL_INLAKH x 100000 / (CLOSE x CONTRACTS)` on futures rows). That matters
because an earlier version of this file assumed NIFTY lot 50 for July 2024 when
it was actually **25**, which overstated every NIFTY lot cost by 2x. The
derivation over the full archive gives NIFTY 75 until 2021-05-28, then 50, then
**25 from 2024-04-26**; BANKNIFTY 25 until 2023-05-26, then 15. See
`docs/PHASE-0.md`.

With the correct lot, **26.7% of NIFTY option strikes and 21.9% of BANKNIFTY
strikes cost INR 2,000 or less per lot**, so this capital is workable. But the
liquid, tradeable band is **INR 0-450 per lot**, and note that band is expressed
in **rupees, not percent**. It does not move when capital moves. Above INR 450,
NIFTY volume collapses to a median 36-40 contracts a day, and above INR 2,000 it
is zero.

An INR 850 position at NIFTY lot 25 buys a premium of up to **INR 31.53**, which is
a lot cost of 0-790 and sits in the two deepest bands. That is why the position is
comfortably liquid for NIFTY even though the *absolute* premium is small.

**The risk limit bounds the MAXIMUM LOSS, not the ticket cost, and the difference
is the charges.** A ticket priced at exactly INR 800 (premium 32 x lot 25) has a
maximum loss of **INR 849.18**, because getting in and out costs about INR 49 more.
For a long option the risk *is* the maximum loss — the premium plus the round trip,
since it can go to zero — so a risk limit stated as INR 800 has to bound that, not
the ticket cost. Sizing to the cost overshoots the limit by 6% on every trade.
`contract.max_affordable_premium` solves for the real number rather than deriving
it, so it stays correct if the charge rates change.

| Per-trade risk | Premium at lot 25, no slippage | with 0.5 slippage |
|---|---|---|
| INR 800 (0.80%) | 30.04 | 29.54 |
| **INR 850 (0.85%)** | **32.03** | **31.53** |

The lot size in force also moves this number, and it changed three times inside
the backtest window: the same INR 850 reaches a premium of about 15.52 at a lot
of 50 and 10.18 at a lot of 75. So the cap is not a constant and must be resolved
from the lot timeline for the day being traded.

**Owner decision, taken (2026-09-30): raise the per-trade limit to 0.85% (INR
850).** Note the earlier framing of this choice was slightly wrong: it was
described as "raise to 0.85% to keep buying the INR 32 premium", but the INR 32
figure came from a **zero-slippage** calculation. `ledger.settle` requires
`slippage` to be passed precisely because defaulting it to zero asserts fills are
free, so the honest figure at 0.85% is **INR 31.53**. A premium of exactly INR
32.00 would need INR 861.67 of risk (0.8617%). The gap is 47 paise and both
premiums sit inside the same liquid band, so it changes position size, not
whether the strategy is tradeable.

The daily loss stop had to move with it: 2.4% of 1,00,000 against a 0.85% per-trade
risk absorbs only 2.8 losses, so the day would have halted one trade earlier than
intended. It is now **2.55% (INR 2,550)**, which is exactly 3 losses. The 10%
drawdown limit needed no change — it absorbs 11.76 losses at the new per-trade
risk, down from 12.5, comfortably above the floor of 10 that `validate_policy`
enforces. That ratio check is why the three numbers cannot drift apart silently.

Volume, not open interest, is the liquidity test. Open interest is misleading
for a long premium: the INR 1,000-2,000 NIFTY band holds 11.6% of the chain's
open interest at a median of 2,800 contracts, yet only 61% of its strikes trade
at all and the median traded volume is 40 contracts a day. The INR 450-1,000
band is the sharper case: median OI 9,762, higher than the band above it, but
median volume of 36. Deep OI in a strike nobody transacts is not liquidity. The
sub-INR-200 band
shows high OI and volume but is far out of the money and is not where real money
goes.

## Fill and cost model

A paper P&L is only evidence if the fill is realistic, so `src/fno/ledger.py`
prices every trade through three steps rather than assuming the mid:

- **You pay the ask.** A long option is bought lifted and sold into the bid, so
  entry fills at `ask + slippage` and exit at `bid - slippage`. `slippage` is a
  per-point rupee amount, the unit a trader can reason about, and it is a
  required argument rather than a default of zero — a zero-slippage assumption
  is not a simplification, it is a claim that fills are free.
- **Charges are a full round trip**, itemised so the ledger can be checked
  against a broker statement when the two disagree. See the breakdown above.
- **The lot is the one in force that day**, resolved from the derived timeline
  via `settle_on`. NIFTY was 75, then 50, then 25 across the backtest window, so
  booking today's lot would misprice every 2022 cost by 2x. A date the timeline
  does not cover is refused, not guessed.

`max_loss_inr` is reported per trade because it is the figure the risk rules are
supposed to bound: the premium paid plus the charges to enter and leave it. A
long option cannot lose more than that, which is what makes it the only position
shape the limits can price in advance. It is computed from the fill rather than
from the INR 800 target, which is a decision and not a limit.

The charge rates are the discounts defaults already documented above, not a
broker statement. When a real account's contract notes differ, the account wins.

### Why the rupee size is held near INR 850

The owner's net profit target is about INR 400 after roughly INR 50 of charges,
from a gross target near INR 450. Charges were checked component by component:
brokerage INR 20 x 2, STT 0.125% on the sell premium only, exchange 0.035% on
premium both sides, stamp 0.015% on the buy side only, and 18% GST on the
charges rather than the premium, which totals about INR 49 on an INR 850 position.
These are implemented in `src/fno/ledger.py` and pinned by tests, so the target
arithmetic below cannot drift away from them.

The cost is much more punishing on small positions than a straight "charges
scale with premium" would suggest, because the brokerage is flat per order and
dominates a small trade: an INR 100 position pays INR 47.45, which is **47% of
its turnover**; INR 800 pays INR 49.18, 6.2%; INR 4,000 pays INR 57.11, 1.4%.
So charges do rise with size, but far more slowly than size does, and the
roughly INR 49 on a INR 850 trade is already 12% of a INR 400 profit.
**Do not take a trade targeting under about INR 150 net.**

Against an INR 850 position, INR 450 is a 53% gain, which is ordinary for a long
option. Against INR 200 it would be a 225% gain, which forces a far
out-of-the-money strike that must rise 2.25x. That is a lottery ticket, not a
system.

**This is why raising capital from 40,000 to 1,00,000 lowered the percentages
instead of raising the rupee size.** At 2% of 1,00,000 the position would be
INR 2,000, squarely in the illiquid band, so the strategy would have become
untradeable to buy a bigger position. The per-trade amount stays near INR 850 and
the percentages fall to match:

| Capital | Per trade | Daily stop | Drawdown |
|---|---|---|---|
| INR 40,000 | 2% = 800 | 6% = 2,400 | 25% = 10,000 |
| INR 1,00,000 | 0.8% = 800 | 2.4% = 2,400 | 10% = 10,000 |
| **INR 1,00,000 (owner, 2026-09-30)** | **0.85% = 850** | **2.55% = 2,550** | **10% = 10,000** |

Same strategy, same economics, same INR 450 target. The extra capital buys
drawdown runway before the gates fail the run, not a more aggressive strategy.
The last row is the per-trade raise the owner took; the drawdown column is
unchanged, and the daily stop moved only to keep absorbing three losses.

### The three limits are tied together

Raising per-trade risk without raising the other two silently shrinks how many
losses each can absorb. At 2% per trade with the old limits, the 2% daily stop
was a single losing trade and the 10% drawdown only five, so an ordinary losing
streak failed the run for bad luck. The shipped set:

| Limit | Value | Rupees | Absorbs |
|---|---|---|---|
| Risk per trade | 0.85% | 850 | one trade. Binds the **maximum loss** (premium + round trip), not the ticket cost — see the premium cap above. |
| Daily loss stop | 2.55% | 2,550 | 3 losing trades |
| Paper drawdown | 10% | 10,000 | 12 losing trades |
| Total loss cap | INR 30,000 | 30,000 | kill switch, above the drawdown limit |

`validate_policy` refuses any set where the daily stop absorbs fewer than 3
losses or the drawdown fewer than 10, so this cannot silently recur.

Note that 30 closed trades at INR 400 net is INR 12,000, or +12% on INR 1,00,000
over the 50-trading-day observation window (roughly 10 weeks, not two months; it
was +30% at the earlier 40,000 capital). That is an aspiration, not a gate: the
go/no-go gate stays "net expectancy strictly greater than zero" so the strategy is
never tuned to hit a number.

## Risk limits

All three limits below are fractions of `capital.paper_capital_inr`, which the
owner set to INR 1,00,000 on 2026-09-26 (raised from 40,000). That value is the denominator for every
percentage in this file, must stay fixed for a counted window, and rescales all
three if changed. See "Sizing at INR 1,00,000" above for the measurement and
reasoning behind the values.

| Gate | Value | Rationale |
|---|---|---|
| Maximum paper drawdown | 10 percent of paper capital | Preserves capital for continued testing. Absorbs 12 losing trades. |
| Maximum risk per trade | 0.8 percent of paper capital, as maximum loss | Buys into the liquid option band at this capital. Bounding the max loss rather than the cost is what makes this limit enforceable. |
| Maximum daily loss stop | 2.55 percent of paper capital | Caps single-day damage. Absorbs 3 losing trades. |

### Scope of each loss control

The four loss controls apply over deliberately different spans, which is the
point: each one is the only control that covers its own failure mode.

| Control | Scope | Resets | Job |
|---|---|---|---|
| Risk per trade | one trade | no | size each bet |
| Daily loss stop | one calendar trading day | **yes, next morning** | circuit breaker |
| Paper drawdown | peak to trough, whole window | no | strategy is broken |
| Total loss cap | **lifetime, absolute rupees** | **never** | **kill switch** |

The total loss cap is the **overall** limit, not the daily one, and it is
expressed in rupees rather than percent on purpose. "I will lose at most INR X"
needs no denominator, so it cannot be reframed by a favourable mark to equity.
It is also the only control that survives a bad regime: the daily stop resets
each morning, so a systematically losing system can be stopped repeatedly and
still bleed indefinitely, and drawdown is measured from peak, so it understates
damage whenever a new high is never reached. The rupee cap is the backstop for
exactly those two cases.

`live.default_total_loss_rupee_cap` is set to **INR 30,000** (owner, 2026-09-26),
which is 30% of paper capital and sits well above the 10% drawdown limit with
real headroom, so it engages on a gap rather than during ordinary variation.
`evaluate_live_approval` still returns False unconditionally: live execution
does not exist in this repository and both `mode.live_trading` and
`mode.order_placement` are false. Setting the cap cannot enable live trading.

### Cap coherence

The rupee cap and the percentage limits describe the same money, so an
incoherent pair is refused by `validate_policy` rather than merely reported. The
cap must exceed:

- one day's loss stop, or the cap always breaches first and the daily circuit
  breaker can never fire;
- per-trade risk, or a single ordinary losing loss breaches a limit that is
  meant to be a backstop, not a stop;
- the drawdown limit, or the kill switch fires before the gates would already
  have failed the run for independent reasons.

In practice the cap belongs well above the 10 percent drawdown limit, so it only
engages on a gap, a bad fill, or a bug that the percentage gates cannot see.
Options can gap through a stop, which is the case it exists for.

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

- **System book:** the only evidence the gates may judge. Reach the gate through
  `guardrails.evaluate_paper_from_books`, which takes the book and derives the
  metrics itself; `evaluate_paper` accepts bare numbers, so calling it directly
  would allow a blended expectancy to be handed in.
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
- The default live total-loss cap is INR 30,000 (owner-approved 2026-09-26). It is a kill switch only; live trading and order placement remain disabled, and any live system needs a separate reviewed change.
- Live execution does not exist in this codebase.
- Even a policy that looks fully enabled with a positive cap must still fail
  because this repository is paper-only.

## Owner sign-off still required

The owner must still review all paper results against every gate before any
go/no-go decision, and the 50-day paper window has not run. The total-loss rupee
cap is now set (INR 30,000). What remains is the go/no-go review itself.

Do not enable the live flags in this repository. A separate, reviewed
implementation and deployment would be required before any live approval could
return `true`.
