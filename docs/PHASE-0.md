# Phase 0/1 — Verified facts (historical record)

**Status:** Paper guardrails, repository and public-data foundation are complete.
Account/provider items from the original plan were retired by owner decision
(2026-11-29): no broker source, no rule-based entry conditions — the page is a
visual flux market status. See `docs/STATUS.md` for the decisions and
`docs/GUARDRAILS.md` for the enforced limits.

## Complete

- Private repo `sdachary/fno`, no payment method attached.
- Paper gates documented in `docs/GUARDRAILS.md` and enforced by
  `config/policy.toml`; missing live-cap approval fails closed.
- Go-live gates and total-loss cap set by the owner: INR 30,000.

## NSE F&O bhavcopy ends 2024-07-05 (verified 2026-09-26)

| Archive | 2024-07-05 | 2024-07-08 | 2026-09-25 |
| --- | --- | --- | --- |
| `fo{DD}{Mon}{YYYY}bhav.csv.zip` | 200 | **404** | **404** |
| `ind_close_all_{DDMMYYYY}.csv` | 200 | 200 | 200 |

- **2021-01-01 to 2024-07-05** — 869 trading days of free option chain. The
  fetcher touched all 2,095 calendar dates and collected every session the
  archive offers.
- **2024-07-08 onward** — no free option chain exists. The full archive was
  migrated to Oracle by `fno-oracle-backfill` (2026-12-06): 1,282 FO manifest
  records, 2,166 index records, 1,468 index bars.

### Backfill classification (verified 2026-09-26)

| Bucket | Count | Meaning |
| --- | --- | --- |
| collected | 869 | bhavcopy on disk |
| weekend | 593 | no session, never a gap |
| holiday | 80 | weekday, no index close, no session |
| unpublished | 553 | confirmed session, no free source (552 post-cutoff + 2021-03-30) |
| **gap** | **0** | **recoverable — none remain** |

`classify_gaps` in `src/fno/nse.py` reports `gap` only for a confirmed session
the F&O manifest has no attempt record for. Without index records it raises
rather than guessing, because otherwise every gap would look like a holiday.
The "~80-session hole 2024-07-06 → 2024-10-31" claim in older documents was
**false** (see `docs/AUDIT-2026-12-04.md`).

## Lot sizes and expiry calendar, derived from the bhavcopy

The bhavcopy carries no lot-size column, so sizes are derived from traded
value: for a futures row `CLOSE × CONTRACTS × market_lot`, hence

```
lot = VAL_INLAKH × 100000 / (CLOSE × CONTRACTS)
```

Futures rows only; a value is believed as a change only after three consecutive
sessions. Over all 869 stored days:

| Symbol | In force from | Lot size |
| --- | --- | --- |
| NIFTY | 2021-01-01 | 75 |
| NIFTY | 2021-05-28 | 50 |
| NIFTY | 2024-04-26 | 25 |
| BANKNIFTY | 2021-01-01 | 25 |
| BANKNIFTY | 2023-05-26 | 15 |

This corrected a real error: the July 2024 liquidity analysis assumed NIFTY lot
50, but lot 25 had been in force since 2024-04-26, doubling every cost estimate.

The expiry calendar comes from `EXPIRY_DT`: 869 sessions per symbol, 203 distinct
NIFTY expiries, 7-day weekly cadence with long-dated calendars alongside.

```sh
PYTHONPATH=src python3 -m fno.nse --kind lots
PYTHONPATH=src python3 -m fno.nse --kind expiries --out data/nse/expiries.json
```
