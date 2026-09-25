# Phase 0 — Accounts and Guardrails

**Status:** Repository creation complete. Numeric guardrail definition complete. Account, API, and data checks are OPEN.

## Checklist

- [x] Create a private GitHub repo and add no payment method
  - **DONE:** User-created private repo `sdachary/fno` is the origin.
- [ ] Open the Fyers account and create an API app
  - **OPEN:** Requires account access.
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
  - **DONE:** Numeric thresholds documented in `docs/GUARDRAILS.md` and enforced in `config/policy.toml`. Owner approval required for any live cap.

## Next phase

Phases overlap; Phase 1 (Data foundation) work may begin alongside open Phase 0 items. Account items are not a hard gate.