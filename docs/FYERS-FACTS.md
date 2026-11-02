# Fyers API — measured facts

Every number here was measured against the live API with the owner's own
non-trading app, on the dates shown. Nothing is copied from the documentation:
where the docs and the measurements disagree, the measurement wins and the
disagreement is written down.

**App kind: non-trading.** Fyers splits individual apps into *Trading*
(order placement, mandatory static IP, one per user, IP locked for 7 days) and
*Non-trading* (data only, no static IP, multiple allowed). This project uses
non-trading: it has no order path, by design.

**Plan: Standard (free).** 5 requests/second, 50/minute, 5,000/day. Prime
extends history and throughput; not needed.

## Authentication

| Fact | Measured |
|---|---|
| Auth flow | `GET /api/v3/generate-authcode` → browser → `POST /api/v3/validate-authcode` with `appIdHash = sha256("client_id:secret_id")` |
| Access-token lifetime | **Expires daily at 06:30 IST.** The docs say so, and there is no renewal path (below) |
| Refresh-token API | **DISABLED.** `POST /api/v3/validate-refresh-token` answers `{"code": -16, "message": "Refresh token API is currently disabled to comply with SEBI regulations."}` (HTTP 400) — verified 2026-11-02 with a real app, a real refresh token and the real account PIN. The same endpoint answered `-502 "Please provide your valid pin"` on 2026-10-15, so it was live three weeks earlier |
| Consequence | **No unattended renewal.** The owner logs in once per trading day; the access token lives in `Work/.secrets/sops/fyers.env` as `FYERS_ACCESS_TOKEN` until 06:30 the next day. The job must fail closed naming the expired token — never synthesise a quote |
| User-Agent | **Required.** urllib's default `User-Agent: Python-urllib/3.14` is banned by the Cloudflare layer in front of `api-t1.fyers.in`: HTTP 403 HTML, `error code: 1010` (banned browser signature). The broker never sees the request, so the failure reads like a bad credential. Measured 2026-11-02: the same POST returns 403 HTML under the urllib default and Fyers' own JSON `-437 invalid auth code` under `fno-research/1.0` or `curl/8.5.0`. `src/fno/fyers.py` sets the header for every call |

## History reach (`/data/history`, index `NSE:NIFTY50-INDEX`)

| Series | Reach | Evidence |
|---|---|---|
| Daily candles | **2022-01-01 onward** (≈5 years). 2021-11 and 2021-01 are refused with `-50 "Invalid input"`; 2022-01-01..2022-01-10 returns 6 candles | measured 2026-11-02 |
| Intraday, 5-minute | **Exactly 1 year.** 2025-11-03 returns 75 bars; 2025-10-31 is refused with `-50`. 75 bars = the full 09:15–15:30 session | measured 2026-11-02 |
| Refusal shape | `-50 "Invalid input"` (HTTP 422) means the *request* is out of range — a window boundary or a date before a contract existed — not "no data" | measured 2026-11-02 |

## Expired F&O (`/data/history/fno/expired/*`) — the post-bhavcopy-cutoff archive

The NSE F&O bhavcopy stopped on 2024-07-05, so everything after that date
exists only through this API.

| Fact | Measured |
|---|---|
| `expiry-dates` | Returns `data.expiry_dates.options` (weekly expiries) and `.futures` (monthly). **The list follows exchange holiday adjustments**: October 2025 shows 2025-10-20 and 2025-10-28, not the Thursdays 2025-10-23/30; January 2026 shows 2026-01-27, not 2026-01-29. Querying a date that was never an expiry returns `-50` — it is not a hole in the data |
| `underlying-symbols` | Returns every contract of that expiry (`NSE:NIFTY24JUL23350CE`, …). 22/22 expiries tested across 2024-11 → 2025-03 returned their full contract lists; 215–538 option contracts per weekly expiry, 522 for 2026-10-27 |
| **Daily history of an expired contract** | **Reachable for expiries from ~2024-11-02 onward (2 years).** 2024-11-28 works (range must start at the contract's own listing week, e.g. 2024-11-21); 2024-10-31 and earlier are refused with `-50` even when the range starts inside the contract's life |
| **Intraday history of an expired contract** | Reachable further back — 2024-07-25 returned 75 five-minute bars — but capped at **10 requests/day**, so it is a spot-check tool, not an archive |
| Row shape | `[epoch, o, h, l, c, oi, volume, iv, delta, gamma, theta, vega]` — open interest, volume, implied volatility and greeks come with every daily bar. Richer than the bhavcopy, which carried no OI change and no greeks |
| Request cost | One request per contract, and one request returns that contract's whole life (listing → expiry). A monthly expiry's chain is ~60 contracts if you keep a ±1500-point strike band |

## Live option chain (`/data/options-chain-v3`)

`greeks=1` returns, per option row: `ask`, `bid`, `ltp`, `ltpch`, `ltpchp`,
`oi`, `oich`, `oichp`, `prev_oi`, `volume`, `strike_price`, `option_type`,
`symbol`, `fyToken`, and a `greeks` object holding `delta`, `gamma`, `theta`,
`vega` and **`iv`**. The envelope also carries `callOi`, `putOi` (totals),
`expiryData` (`date`, `expiry` epoch, `expiry_flag` — `W` weekly) and
`indiavixData`.

So the plan's open question — "what fields does Fyers return for option
chains: bid, ask, OI, IV, greeks" — is answered: **all of them, plus OI change,
previous OI and volume.**

## What the union of sources now covers

| Window | Options (daily, with OI/IV/greeks) |
|---|---|
| 2021-01-01 → 2024-07-05 | NSE bhavcopy (existing archive) |
| **2024-07-06 → 2024-10-31** | **nothing** — ~80 sessions lost, the only gap in the union |
| 2024-11-02 → 2026-11-02 | Fyers expired-contract daily (~500 sessions, never seen by any rule) |

The second window is a clean, out-of-sample set larger than the 50-session
minimum the project needs.
