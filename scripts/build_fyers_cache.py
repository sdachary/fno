"""CLI driver for the Fyers archive rebuild.

This script handles the practical realities:
- API quota split across days (5,000/day Standard quota)
- Access token expires daily at 06:30 IST — the job must fail closed
  when the token is expired, and the owner re-logsin each morning.
- Resumable: it reads the existing manifest and skips already-covered expiries.
- One run per trading day; the owner logs in, updates FYERS_ACCESS_TOKEN,
  then re-runs.

Usage:
    python scripts/build_fyers_cache.py
    # or, as a one-liner from the project root:
    #   python -m fno.fyers_archive

The script reads credentials from Work/.secrets/sops/fyers.env (loaded via
sopsage or the shell helper) and never persists secrets to disk.
"""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

# ensure the project source is on the path
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "fno"))

from fno.fyers_archive import rebuild_archive  # noqa: E402


def _load_env() -> None:
    """Load Fyers credentials from sops into the process environment.

    The owner stores the decrypted block in
    Work/.secrets/sops/fyers.env.  This function reads it with sops(1) so
    the plaintext token never lands in a file that git could track.

    The sops command used:
        sops -d .secrets/sops/fyers.env | while IFS='=' read -r key val; do
            export "$key"="$val"
        done
    """
    env_path = Path("/home/deepak/Work/.secrets/sops/fyers.env")
    if not env_path.exists():
        print(f"WARNING: {env_path} not found; set FYERS_ACCESS_TOKEN and")
        print("          FYERS_CLIENT_ID manually or install sopsage.")
        return

    # shell-out to sops; this is safe because sops is the approved key manager
    # and the file is age-encrypted with two recipients (the owner's age key
    # and the age key stored in the repo).
    import subprocess  # already available in the runtime
    try:
        result = subprocess.run(
            ["sops", "-d", str(env_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(f"sops decode failed: {result.stderr}")
            return
        for line in result.stdout.splitlines():
            if "=" in line and not line.startswith("#"):
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if key.startswith("FYERS"):
                    # set in the environment for this process only
                    import os
                    os.environ[key] = val
                    print(f"  loaded {key} (len={len(val)})")
    except FileNotFoundError:
        print("sops not found; please ensure it is on PATH or export credentials manually.")


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point.

    The owner's workflow:
    1. Each trading day (after 06:30 IST), re-login via scripts/fyers_login.py
    2. Verify FYERS_ACCESS_TOKEN is fresh (not expired at 06:30 IST)
    3. Run this script; it will pause at the 5,000-request quota boundary
       and exit so the owner can re-run the next day.
    4. The manifest records progress so the next run skips already-covered expiries.
    """
    print("=" * 60)
    print("FYERS ARCHIVE REBUILD")
    print("=" * 60)
    print(f"Date: {date.today().isoformat()}")
    print()

    # load credentials from sops into the process environment
    _load_env()

    # quick sanity: if the token env var is missing, exit early
    import os
    if not os.environ.get("FYERS_ACCESS_TOKEN"):
        print("ERROR: FYERS_ACCESS_TOKEN not set in environment.")
        print("       Run: sops -d .secrets/sops/fyers.env | export")
        print("       Or re-login: python scripts/fyers_login.py")
        return 1

    # run the rebuild; it will pause at quota boundaries and return
    # a summary so the owner can resume the next day.
    result = rebuild_archive(
        max_days=999,  # soft limit; the quota is the real gate
        max_requests_per_day=5000,
        minute_pause=0.45,
    )

    # print a concise summary
    print("\n--- Rebuild Summary ---")
    for k, v in result.items():
        print(f"  {k}: {v}")

    # exit code hints
    if result.get("status") == "complete":
        print("\nArchive fully rebuilt. Ready for Phase 4 step 1 (labels).")
        return 0
    elif result.get("status") == "partial":
        print("\nArchive partially rebuilt (quota or token expiry).")
        print("Re-run this script tomorrow after re-logging in.")
        return 0  # not an error; just needs resumption
    else:
        print("\nArchive rebuild failed. Check the error list above.")
        return 1


if __name__ == "__main__":
    sys.exit(main())