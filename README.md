# fno — Options Signals Research

**Status:** Phase 0 — private repository and paper guardrails complete. Research and paper trading only.

## Scope

This project studies Nifty and Bank Nifty long options (calls and puts) under a
strict paper-trading mandate. It is **not** investment advice and contains no
live order-placement code, no payment methods, and no real-money credentials.

No secrets are stored in this repository. All configuration lives in
`config/policy.toml` and is machine-readable.

This repository cannot approve or execute live trading; any future live system
would require a separate reviewed change after go/no-go. No live rupee cap is
set. Live flags (`live_trading`, `order_placement`) are disabled and must never
be enabled in this codebase.

## Policy summary (guardrails)

- **Mode:** `paper`. Live trading and order placement are disabled.
- **Instruments:** Nifty and Bank Nifty options; long calls and puts only.
- **Missing data:** `NO_TRADE`.
- **Minimum paper evidence:** 50 trading days and 30 closed trades.
- **Net expectancy:** strictly greater than INR 0 after all costs.
- **Maximum paper drawdown:** 10 percent of paper capital.
- **Maximum risk per trade:** 0.5 percent; daily loss stop: 2 percent.
- **Scheduled-run reliability:** missed/failed runs below 2 percent, zero rule violations.
- **Market regimes:** results must hold in up, down, and sideways regimes.
- **Model baseline:** any model must beat the rules-only baseline after costs;
  otherwise the rules-only strategy remains the candidate.
- **Live cap:** no default live total-loss rupee cap. A missing
  owner-approved cap makes any live approval fail closed.

## Test command

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Verification

```bash
python3 --version
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 -m compileall -q src tests
git diff --check
```