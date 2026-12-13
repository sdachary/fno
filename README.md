# fno — Options Signals Research

**Status:** Phase 0 — private repository and paper guardrails complete. Research and paper trading only.

## Scope

This project studies Nifty and Bank Nifty long options (calls and puts) under a
strict paper-trading mandate. It is **not** investment advice and contains no
live order-placement code, no payment methods, and no real-money credentials.

No secrets are stored in this repository. All configuration lives in
`config/policy.toml` and is machine-readable.

This repository cannot approve or execute live trading; any future live system
would require a separate reviewed change after go/no-go. The default live
total-loss cap is INR 30,000 (owner-approved); it never enables trading. Live flags (`live_trading`, `order_placement`) are disabled and must never
be enabled in this codebase.

## Policy summary (guardrails)

- **Mode:** `paper`. Live trading and order placement are disabled.
- **Instruments:** Nifty and Bank Nifty options; long calls and puts only.
- **Missing data:** `NO_TRADE`.
- **Minimum paper evidence:** 50 trading days and 30 closed trades.
- **Net expectancy:** strictly greater than INR 0 after all costs.
- **Maximum paper drawdown:** 10 percent of paper capital.
- **Maximum risk per trade:** 0.85 percent; daily loss stop: 2.55 percent.
- **Scheduled-run reliability:** missed/failed runs below 2 percent, zero rule violations.
- **Market regimes:** results must hold in up, down, and sideways regimes.
- **Model baseline:** any model must beat the rules-only baseline after costs;
  otherwise the rules-only strategy remains the candidate.
- **Live cap:** INR 30,000 default total-loss kill switch; a missing or
  missing-cap approval still makes any live approval fail closed.

## Two books: suggested versus taken

Every suggestion is recorded whether or not it was taken, and every owner-taken
trade is recorded too. They are kept in separate books and the gates judge only
the system book — see `docs/GUARDRAILS.md` and `src/fno/books.py`.

The delta between the books is the learning signal: which signals you skipped,
which trades you added with no signal at all, and which you took on a different
strike. Each override carries a reason code, and each row carries the
`config_version` that produced it, so conditions changed in response to a
reviewed mistake are always validated on later data rather than retrofitted onto
the window already being counted.

## Test command

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Data

**Oracle Autonomous Database is the only production source of truth.** The
daily job reads the paper book, manifests, lot timeline and index cache from
Oracle and writes new rows there; the runner keeps no state. A one-time CI
backfill (`fno-oracle-backfill`) migrated the full NSE archive into Oracle
(book 4, fo 1,282, index 2,166 records, 1,468 index bars). The previous local
`data/` directory has been removed. Small committed slices under
`tests/fixtures/` keep offline tests and CI meaningful.

Phase 1 fetches the official NSE F&O bhavcopy from `nsearchives.nseindia.com`.
It needs no API key and is the automatic fallback when the primary broker API
is unavailable, so broker maintenance cannot create a hole in the paper-trading
sample.

```bash
# fetch a range into data/nse/fo, recording every date in data/nse/manifest.jsonl
PYTHONPATH=src python3 -m fno.nse --start 2021-01-01 --end 2026-09-26

# report collected dates and candidate gaps without downloading
PYTHONPATH=src python3 -m fno.nse --start 2021-01-01 --end 2026-09-26 --dry-run
```

The manifest is append-only, so an interrupted run resumes by re-running the
same command: a day already stored is recorded `cached` and not re-fetched. A
date is only counted as collected when a non-empty body was actually written, so
gaps stay visible instead of being silently skipped. Reported gaps are
*candidates* — weekends and exchange holidays also return HTTP 404, and telling
them apart needs the holiday calendar, which is not built yet.

`data/` is gitignored. Raw archives are kept unmodified so an upstream format
change is always recoverable.

## Published decision terminal

Cloudflare Pages serves `web/` through its native Git integration. The page in
`web/index.html` combines two independent sources:

- `web/signals.json` carries the once-per-session Oracle-backed decision and
  evidence. The scheduled GitHub Actions job regenerates it in `public/`, copies
  only that JSON file to `web/signals.json`, and commits it to `main`.
- `/api/live` is the same-origin Pages Function for observation-only NSE cash
  market data. The browser refreshes it every 30 seconds without waiting for
  the daily job.

The workflow never replaces `web/index.html` with the legacy generated panel
and never uses a Cloudflare deploy token. Missing values stay unavailable;
there is still no order-placement path.

### Synthetic finance corpus (KAN-267)

`src/fno/synth.py` invents the GST / tax / transaction text used to train the
finance embeddings model. It is synthetic by construction — fixed vocabularies,
a seeded PRNG, fictional vendors, no GSTIN, PAN, account or phone number — so
the corpus is reproducible, contains no real user data and needs no network.

```bash
PYTHONPATH=src python3 -m fno.synth 5     # print a few records
PYTHONPATH=src python3 -c "from fno import synth; print(len(synth.to_jsonl(synth.generate(50000))))"
```

## Verification

```bash
python3 --version
PYTHONPATH=src python3 -m unittest discover -s tests -v
node --test tests/test_live_function.mjs tests/test_visuals.mjs tests/test_frontend.mjs
python3 -m compileall -q src tests scripts
git diff --check
```
