# Phase 0 — Accounts and Guardrails

**Status:** Private repository, payment-method verification, and paper guardrails complete. Live-cap input, account, API, and data checks are OPEN.

## Checklist

- [x] Create a private GitHub repository
  - **DONE:** User-created private repo `sdachary/fno` is the origin.
- [x] Confirm no payment method is attached
  - **DONE:** Verified GitHub Free, no payment method, no next payment due, and metered usage fully covered by included usage.
- [ ] Open the Fyers account and create an API app
  - **OPEN:** Requires account access. Fyers confirmed as the single provider (free, no payment method, minute history from 2017).
- [ ] Prove unattended Fyers login works (fallback: Angel One)
  - **OPEN:** Requires account access.
- [ ] Check Fyers option-chain fields: bid, ask, OI, IV, greeks
  - **OPEN:** Requires API access.
- [ ] Check how far back Fyers intraday candles go
  - **OPEN:** Requires API access.
- [ ] Join the TypeSafe Jev waitlist and note gateway fallbacks
  - **OPEN:** Requires external sign-up.
- [ ] Create the Cloudflare account and a Pages project
  - **OPEN:** Requires account creation.
- [ ] Create a Kaggle account for training notebooks
  - **OPEN:** Requires account creation.
- [ ] Write the go-live gates and the total-loss cap with numbers
  - **DONE:** Paper gates are documented in `docs/GUARDRAILS.md`, enforced in `config/policy.toml`, and missing live-cap approval fails closed.
  - **OPEN:** The owner must supply and approve a concrete total-loss rupee cap.

## Next phase

Phases overlap; Phase 1 (Data foundation) work may begin alongside open Phase 0 items. Account items are not a hard gate.

## Data sources (decided 2026-09-26)

- **Primary:** Fyers API — free, minute history from 2017-07-03, full option-chain greeks.
- **Fallback:** NSE archives (`nsearchives.nseindia.com` bhavcopy / FO) — official, free, no API key. Used automatically when Fyers is unavailable so a broker maintenance window cannot create a gap in the paper-trading sample.
- **Cross-check:** overlapping Fyers and NSE bars are compared; disagreements are flagged for review.
- **Excluded:** TradingView. No official API — every client reverse-engineers its private WebSocket, anonymous access caps at 5,000 bars, and its ToS restrict automated collection. Not reproducible enough for evidence.
- NSE's live `/api/option-chain-indices` JSON needs a cookie handshake and is ToS-restricted: occasional checks only, never the pipeline backbone.

### NSE F&O bhavcopy ends 2024-07-05 (verified 2026-09-26)

The fallback is **not** a substitute for the broker at recent dates. Live probe:

| Archive | 2024-07-05 | 2024-07-08 | 2026-09-25 |
| --- | --- | --- | --- |
| `fo{DD}{Mon}{YYYY}bhav.csv.zip` | 200 | **404** | **404** |
| `ind_close_all_{DDMMYYYY}.csv` | 200 | 200 | 200 |

NSE discontinued the daily F&O bhavcopy after 2024-07-05; the index close archive
continues to the present. So:

- **2021-01-01 to 2024-07-05** — 869 trading days of free option chain, enough for
  the backtest. This range is complete: the fetcher touched all 2,095 calendar
  dates in 2021-01-01 to 2026-09-26 and collected every session the archive
  offers.
- **2024-07-08 onward** — ~560 trading days of option chain exist nowhere free.
  The broker API is the only source.

Consequence: the backtest window is fixed at 2021-01-01 to 2024-07-05, and the
50-day paper forward test *requires* Fyers credentials. Fyers is therefore load
bearing for anything after 2024-07-05, not merely preferred.

### Verified backfill classification (2026-09-26)

The index close archive was pulled for the same 2,095 calendar dates and used as
the session oracle. Every uncollected date is now accounted for:

| Bucket | Count | Meaning |
| --- | --- | --- |
| collected | 869 | bhavcopy on disk |
| weekend | 593 | no session, never a gap |
| holiday | 80 | weekday, no index close, no session |
| unpublished | 553 | confirmed session, no free source (552 post-cutoff + 2021-03-30) |
| **gap** | **0** | **recoverable — none remain** |

1,421 confirmed sessions = 869 collected + 552 post-cutoff. **Zero recoverable
gaps**, so the 2021-01-01 to 2024-07-05 option chain is complete as a free
source can make it. The single pre-cutoff absence is 2021-03-30, the date of
NSE's full-day technical outage: the index close was published but no bhavcopy
was ever filed, confirmed 404 on retry.

`classify_gaps` in `src/fno/nse.py` reports `gap` only for a confirmed session the
F&O manifest has no attempt record for, so "retryable" means never tried rather
than "tried and failed". Without index records it raises rather than guessing,
because otherwise every gap would look like a holiday.

Phase 1 details live in the plan: `wiki/plans/fno/signals-plan.md`.
### Lot sizes and expiry calendar, derived from the bhavcopy (2026-09-26)

The bhavcopy carries no lot-size column, so the sizes were previously taken from
recollection. They are now **derived from the archive itself**. NSE publishes
traded value for every row, and for a futures row that value is
`CLOSE x CONTRACTS x market_lot`, so the lot size falls out of the file already
on disk:

```
lot = VAL_INLAKH x 100000 / (CLOSE x CONTRACTS)
```

Futures rows only. Their price is an index-level number, so valuing the day at
the close is accurate; on an option premium the same approximation is far
looser. The result is a ratio rather than an integer, landing within ~1.5% of
the true size, so a value is only believed as a change once it has persisted for
three consecutive sessions — otherwise one corrupt download would invent a
regime and silently reprice every option cost downstream.

Run over all 869 stored days, all expiries within a day agreeing to 0.01:

| Symbol | In force from | Lot size |
| --- | --- | --- |
| NIFTY | 2021-01-01 | 75 |
| NIFTY | 2021-05-28 | 50 |
| NIFTY | 2024-04-26 | 25 |
| BANKNIFTY | 2021-01-01 | 25 |
| BANKNIFTY | 2023-05-26 | 15 |

This corrected a real error. The July 2024 liquidity analysis had assumed NIFTY
lot 50, but the size in force from 2024-04-26 was **25**, so every NIFTY lot cost
in that analysis was overstated by 2x. `docs/GUARDRAILS.md` has been
recomputed. The sizing conclusion survives and in fact strengthens, because an
INR 850 position at lot 25 buys a premium of up to INR 31.53, deep inside the
liquid band.

The expiry calendar is read the same way, from `EXPIRY_DT`: 869 sessions per
symbol, every session listing its live expiries, 203 distinct NIFTY expiries over
the window, on a 7-day weekly cadence with long-dated calendars alongside. This
covers the backtest window only. Expiries for sessions after 2024-07-05 are not
derivable from the archive and belong to the broker feed.

```sh
PYTHONPATH=src python3 -m fno.nse --kind lots
PYTHONPATH=src python3 -m fno.nse --kind expiries --out data/nse/expiries.json
```
