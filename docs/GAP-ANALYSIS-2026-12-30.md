# Gap analysis, 2026-12-30

Reviewed at `f9777ee`. Baseline: 670 Python tests passed (18 skipped), 15 Node tests passed.

## Fixed in this branch

| # | Severity | Gap |
|---|---|---|
| 1 | Critical | `web/index.html` script was a SyntaxError, so the dashboard never ran. Tests only matched strings. |
| 2 | Critical | It also called removed functions (`ladder`, `chart`), and `repeat()` ignored its delay, polling `/api/live` every animation frame. |
| 3 | High | Option lots were stale: 25 from the legacy timeline, or 75 from the fallback, against a published 65 for NIFTY. |
| 4 | High | Equity sizing ignored charges, so max loss exceeded the 0.85% limit. |
| 5 | High | Equity lane reported one symbol's bar-to-bar moves as market breadth. |
| 6 | Medium | `strong_bullish` failed the `bullish` gate (daily, options, backtest). |
| 7 | Medium | A tab with no snapshot showed another market's decision; USD values shown in rupees; US option slots hidden. |
| 8 | Medium | No CI on pull requests; Worker tests never ran in CI; Worker deployed untested. |
| 9 | Medium | Option lanes were never computed on schedule; slot chosen from the wall clock; dispatch inputs spliced into shell. |
| 10 | Low | Every Oracle job installed the finance-embeddings ML stack. |

## Open: needs an owner decision

- **Past paper rows.** Rows booked with the wrong lot stay as they are (append-only). Decide whether to restart the counted window.
- **Backtest and go/no-go.** Gap 6 changes which sessions trade; earlier results need a re-run.
- **Stored lot timeline** in Oracle ends in 2024. It still applies to chains saved before `LOT_SIZE` was kept.
- **Equity lab instrument.** It sizes the NIFTY index as a share, and treats INR capital as USD for SPY.
- **Stale data.** The equity lane labels a card with today's date even if the newest bar is older.
- **Fyers token.** The Worker runs a broker login and stores the token; nothing reads it, and `AGENTS.md` says there is no broker source.
- **Worker deploy and snapshot.** `deploy-worker.yml` ignores `web/signals.json`, so the committed fallback is not redeployed by it.
- **`/api/live`** is public and uncached; each request makes four NSE calls.
- **Docs.** `README.md` still describes Cloudflare Pages and a 30 s refresh.
