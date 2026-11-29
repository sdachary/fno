#!/usr/bin/env python3
"""Three read-only probes against the live Fyers API.

Run after the access token is in the sops file:
    PYTHONPATH=src python3 scripts/fyers_probes.py

Probes:
1. /data/history intraday reach (5-min candles for NIFTY)
2. /data/history/fno/expired/historical-data for post-2024-07-05 expiries
3. Live option chain shape

Exits 0 on all three pass, non-zero on any failure.
"""

from __future__ import annotations

import os
import sys
import pathlib
import json

# Ensure we can import fno.fyers
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import fyers


def load_creds_from_sops() -> fyers.Credentials:
    """Load credentials by decrypting the sops file."""
    import subprocess

    sops_path = pathlib.Path.home() / "Work/.secrets/sops/fyers.env"
    if not sops_path.exists():
        raise RuntimeError(f"sops file not found: {sops_path}")

    result = subprocess.run(["sops", "-d", str(sops_path)], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"sops decrypt failed: {result.stderr}")

    env = {}
    for line in result.stdout.strip().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k] = v

    return fyers.Credentials.from_env(env)


def probe_1_intraday_reach(client: fyers.FyersClient) -> bool:
    """Probe 1: /data/history intraday 5-min candles for NIFTY index.

    Per FYERS-FACTS.md: exactly 1 year reach. 2025-11-03 returns 75 bars;
    2025-10-31 is refused with -50. 75 bars = full 09:15–15:30 session.
    """
    print("\n=== Probe 1: Intraday reach (/data/history 5-min) ===")

    # Test a date within the 1-year window (should return 75 bars)
    # Using a known good date from the facts doc
    try:
        payload = client.history(
            symbol=fyers.NIFTY,
            resolution="5",
            range_from="2025-11-03",
            range_to="2025-11-03",
        )
        candles = fyers.candle_rows(payload)
        print(f"  2025-11-03: {len(candles)} candles returned")

        if len(candles) == 75:
            print("  ✓ PASS: Got 75 candles (full session)")
            result1 = True
        else:
            print(f"  ✗ FAIL: Expected 75 candles, got {len(candles)}")
            result1 = False
    except fyers.FyersError as e:
        print(f"  ✗ FAIL: Fyers error {e.code}: {e.message}")
        result1 = False
    except Exception as e:
        print(f"  ✗ FAIL: Unexpected error: {e}")
        result1 = False

    # Test a date outside the 1-year window (should be refused with -50)
    try:
        payload = client.history(
            symbol=fyers.NIFTY,
            resolution="5",
            range_from="2025-10-31",
            range_to="2025-10-31",
        )
        candles = fyers.candle_rows(payload)
        print(f"  2025-10-31: {len(candles)} candles returned (expected refusal)")
        result2 = False
    except fyers.FyersError as e:
        if e.code == -50:
            print(f"  ✓ PASS: Refused with -50 as expected: {e.message}")
            result2 = True
        else:
            print(f"  ✗ FAIL: Wrong error code {e.code}: {e.message}")
            result2 = False
    except Exception as e:
        print(f"  ✗ FAIL: Unexpected error: {e}")
        result2 = False

    return result1 and result2


def probe_2_expired_fo_history(client: fyers.FyersClient) -> bool:
    """Probe 2: /data/history/fno/expired/historical-data for post-2024-07-05 expiries.

    Per FYERS-FACTS.md: daily history reachable for expiries from ~2024-11-02 onward.
    2024-11-28 works (range must start at contract's listing week).
    """
    print("\n=== Probe 2: Expired F&O history (/data/history/fno/expired/historical-data) ===")

    # First, get expiry dates for a post-2024-07-05 window
    try:
        payload = client.expiry_dates(
            symbol=fyers.NIFTY,
            range_from="2024-11-01",
            range_to="2024-11-30",
        )
        expiry_dates = payload.get("data", {}).get("expiry_dates", {})
        options_expiries = expiry_dates.get("options", [])
        print(f"  Found {len(options_expiries)} weekly expiries in Nov 2024")
    except fyers.FyersError as e:
        print(f"  ✗ FAIL: expiry_dates failed: {e.code}: {e.message}")
        return False
    except Exception as e:
        print(f"  ✗ FAIL: Unexpected error: {e}")
        return False

    if not options_expiries:
        print("  ✗ FAIL: No option expiries found")
        return False

    # Pick the first expiry and get underlying symbols
    test_expiry = options_expiries[0]
    print(f"  Testing expiry: {test_expiry}")

    try:
        payload = client.underlying_symbols(symbol=fyers.NIFTY, expiry_date=test_expiry)
        underlying = payload.get("data", {}).get("underlying_symbols", [])
        print(f"  Found {len(underlying)} contracts for expiry {test_expiry}")

        if not underlying:
            print("  ✗ FAIL: No contracts found")
            return False

        # Pick an ATM-ish call contract
        test_contract = None
        for sym in underlying:
            if "CE" in sym:
                test_contract = sym
                break

        if not test_contract:
            print("  ✗ FAIL: No CE contracts found")
            return False

        print(f"  Testing contract: {test_contract}")

        # Query daily history for this contract
        # Range must start at the contract's listing week (the expiry week start)
        payload = client.fno_history(
            symbol=test_contract,
            resolution="D",
            range_from="2024-11-21",  # Listing week for a Nov 28 expiry
            range_to="2024-11-28",
        )
        candles = fyers.candle_rows(payload)
        print(f"  Got {len(candles)} daily candles for {test_contract}")

        if len(candles) > 0:
            print("  ✓ PASS: Daily history reachable for post-2024-07-05 expiry")
            # Check row shape: [epoch, o, h, l, c, oi, volume, iv, delta, gamma, theta, vega]
            if len(candles[0]) >= 12:
                print(f"  ✓ Row shape OK: {len(candles[0])} columns (epoch, o, h, l, c, oi, volume, iv, delta, gamma, theta, vega)")
            else:
                print(f"  ⚠ Row shape unexpected: {len(candles[0])} columns")
            return True
        else:
            print("  ✗ FAIL: No candles returned")
            return False

    except fyers.FyersError as e:
        print(f"  ✗ FAIL: Fyers error {e.code}: {e.message}")
        return False
    except Exception as e:
        print(f"  ✗ FAIL: Unexpected error: {e}")
        return False


def probe_3_live_option_chain(client: fyers.FyersClient) -> bool:
    """Probe 3: Live option chain shape.

    Per FYERS-FACTS.md: greeks=1 returns per option row:
    ask, bid, ltp, ltpch, ltpchp, oi, oich, oichp, prev_oi, volume,
    strike_price, option_type, symbol, fyToken, greeks{delta, gamma, theta, vega, iv}
    Plus envelope: callOi, putOi, expiryData{date, expiry, expiry_flag}, indiavixData
    """
    print("\n=== Probe 3: Live option chain shape (/data/options-chain-v3) ===")

    try:
        payload = client.option_chain(symbol=fyers.NIFTY, strikecount=15, greeks=1)

        data = payload.get("data", {})
        if not data:
            print("  ✗ FAIL: No data in response")
            return False

        # Check envelope fields
        required_envelope = ["callOi", "putOi", "expiryData", "indiavixData"]
        for field in required_envelope:
            if field not in data:
                print(f"  ✗ FAIL: Missing envelope field: {field}")
                return False
            else:
                print(f"  ✓ Envelope field present: {field}")

        expiry_data = data.get("expiryData", {})
        if expiry_data.get("expiry_flag") == "W":
            print("  ✓ Expiry flag is weekly (W)")
        else:
            print(f"  ⚠ Expiry flag: {expiry_data.get('expiry_flag')}")

        # Check options data structure
        options = data.get("options", [])
        if not options:
            print("  ✗ FAIL: No options data")
            return False

        print(f"  Found {len(options)} option rows")

        # Check first option row for required fields
        first_opt = options[0]
        required_fields = [
            "ask", "bid", "ltp", "ltpch", "ltpchp", "oi", "oich", "oichp",
            "prev_oi", "volume", "strike_price", "option_type", "symbol",
            "fyToken", "greeks"
        ]

        missing = [f for f in required_fields if f not in first_opt]
        if missing:
            print(f"  ✗ FAIL: Missing fields in option row: {missing}")
            return False

        print(f"  ✓ All {len(required_fields)} required fields present in option row")

        # Check greeks sub-object
        greeks = first_opt.get("greeks", {})
        required_greeks = ["delta", "gamma", "theta", "vega", "iv"]
        missing_greeks = [g for g in required_greeks if g not in greeks]
        if missing_greeks:
            print(f"  ✗ FAIL: Missing greeks: {missing_greeks}")
            return False

        print(f"  ✓ All {len(required_greeks)} greeks present: {list(greeks.keys())}")

        # Print sample values for verification
        print(f"\n  Sample option row:")
        print(f"    symbol: {first_opt['symbol']}")
        print(f"    strike: {first_opt['strike_price']}")
        print(f"    type: {first_opt['option_type']}")
        print(f"    bid/ask: {first_opt['bid']}/{first_opt['ask']}")
        print(f"    ltp: {first_opt['ltp']}")
        print(f"    oi: {first_opt['oi']} (prev: {first_opt['prev_oi']}, change: {first_opt['oich']})")
        print(f"    volume: {first_opt['volume']}")
        print(f"    greeks: delta={greeks.get('delta'):.4f}, gamma={greeks.get('gamma'):.4f}, theta={greeks.get('theta'):.4f}, vega={greeks.get('vega'):.4f}, iv={greeks.get('iv'):.4f}")

        return True

    except fyers.FyersError as e:
        print(f"  ✗ FAIL: Fyers error {e.code}: {e.message}")
        return False
    except Exception as e:
        print(f"  ✗ FAIL: Unexpected error: {e}")
        return False


def main() -> int:
    print("Fyers API — Three Read-Only Probes")
    print("=" * 50)

    try:
        creds = load_creds_from_sops()
        print(f"Loaded credentials for client: {creds.client_id}")

        if not creds.access_token:
            print("ERROR: No access token in sops file. Run fyers_login.py first.")
            return 2

        client = fyers.FyersClient(
            client_id=creds.client_id,
            access_token=creds.access_token,
        )

        # Run all three probes
        results = []
        results.append(("Intraday reach", probe_1_intraday_reach(client)))
        results.append(("Expired F&O history", probe_2_expired_fo_history(client)))
        results.append(("Live option chain", probe_3_live_option_chain(client)))

        # Summary
        print("\n" + "=" * 50)
        print("SUMMARY")
        print("=" * 50)
        all_pass = True
        for name, passed in results:
            status = "PASS" if passed else "FAIL"
            print(f"  {name}: {status}")
            if not passed:
                all_pass = False

        if all_pass:
            print("\n✓ All three probes PASSED")
            return 0
        else:
            print("\n✗ One or more probes FAILED")
            return 1

    except Exception as e:
        print(f"\nFATAL: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())