#!/usr/bin/env python3
"""One-time Fyers browser login: turn an auth_code into a refresh token.

Fyers has no officially supported headless login, so this step cannot be
automated away — the owner logs in with a browser roughly twice a month, when the
~15-day refresh token lapses. Everything else is unattended.

Run it on the laptop, never on the server: the refresh token it prints is a
secret that belongs in `Work/.secrets/sops/fyers.env`.

    PYTHONPATH=src python3 scripts/fyers_login.py

Reads FYERS_CLIENT_ID, FYERS_SECRET_ID, FYERS_REDIRECT_URI from the environment
(the same three the app was created with). The account PIN is NOT needed here —
it is only needed later, by the unattended refresh.

It prints the refresh token and nothing else. The 1-day access token is
deliberately withheld: printing it would invite someone to store it, and a stored
access token is stale by morning.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from fno import fyers  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--code",
        help="The auth_code, or the whole redirect URL. Omit to be prompted.",
    )
    args = parser.parse_args(argv)

    try:
        creds = fyers.Credentials.from_env()
    except fyers.FyersError as exc:
        print(
            f"{exc}\n\nSet FYERS_CLIENT_ID, FYERS_SECRET_ID and FYERS_REDIRECT_URI\n"
            "in the environment (the three values the app was created with),\n"
            f"then re-run.  e.g.  sops -d ~/Work/.secrets/sops/fyers.env",
            file=sys.stderr,
        )
        return 2

    print("1. Open this URL in a browser logged in as the Fyers account owner:\n")
    print("   " + fyers.auth_url(creds.client_id, creds.redirect_uri))
    print(
        f"\n2. After login the browser lands on {creds.redirect_uri}\n"
        "   with ?auth_code=... in the address bar. Copy that URL.\n"
    )

    raw = args.code
    if not raw:
        try:
            raw = input("Auth code (or the full redirect URL): ")
        except EOFError:
            print("No auth code given.", file=sys.stderr)
            return 2

    code = fyers.parse_auth_code(raw)
    if not code:
        print("Could not read an auth_code from that input.", file=sys.stderr)
        return 2

    try:
        tokens = fyers.exchange_auth_code(creds, code)
    except fyers.FyersError as exc:
        print(f"Login failed: {exc}", file=sys.stderr)
        return 1

    if not tokens.refresh_token:
        print(
            "Fyers returned no refresh token. The app may not have the refresh\n"
            "flow enabled — check the app settings in the API dashboard.",
            file=sys.stderr,
        )
        return 1

    print("\nAuthenticated. Add these to Work/.secrets/sops/fyers.env:\n")
    print(f"FYERS_CLIENT_ID={creds.client_id}")
    print(f"FYERS_SECRET_ID={creds.secret_id}")
    print(f"FYERS_REDIRECT_URI={creds.redirect_uri}")
    print(f"FYERS_REFRESH_TOKEN={tokens.refresh_token}")
    print("FYERS_PIN=<your Fyers account PIN>")
    print(
        "\nRun:  sops "
        f"{pathlib.Path.home()}/Work/.secrets/sops/fyers.env\n"
        "\nThe refresh token lasts about 15 days — re-run this script then.\n"
        "Treat the token and the PIN as passwords: never commit or paste them."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
