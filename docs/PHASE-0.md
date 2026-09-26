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

Phase 1 details live in the plan: `wiki/plans/fno/signals-plan.md`.