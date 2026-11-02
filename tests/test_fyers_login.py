"""Checks for the one-time login script, which is the monthly critical path.

The script's whole job is to print five lines the owner pastes into an
encrypted file. It has no other output, so a crash anywhere in the print
path either hides the refresh token or leaves the owner without the command
that stores it — which is exactly how the 2026-11-02 run ended: the token
block printed, then `Path` turned out to be undefined and the script died on
its last line. Nothing was lost, but nobody could have known that from the
output.
"""

import contextlib
import io
import os
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

import fyers_login  # noqa: E402
from fno import fyers  # noqa: E402

ENV = {
    "FYERS_CLIENT_ID": "APP-100",
    "FYERS_SECRET_ID": "s3cret",
    "FYERS_REDIRECT_URI": "https://trade.fyers.in/api-login/redirect-uri/index.html",
}


class TestLoginScript(unittest.TestCase):
    def _run(self, argv):
        """Run main() with the token exchange faked; return (rc, stdout)."""

        class FakeTokens:
            access_token = "AT"
            refresh_token = "RT"

        original = fyers.exchange_auth_code
        fyers.exchange_auth_code = lambda creds, code: FakeTokens()
        saved = {k: os.environ.get(k) for k in ENV}
        os.environ.update(ENV)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                rc = fyers_login.main(argv)
        finally:
            fyers.exchange_auth_code = original
            for key, val in saved.items():
                if val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = val
        return rc, buf.getvalue()

    def test_prints_every_line_the_owner_has_to_store(self):
        rc, out = self._run(["--code", "abc123"])
        self.assertEqual(rc, 0)
        self.assertIn("FYERS_CLIENT_ID=APP-100", out)
        self.assertIn("FYERS_SECRET_ID=s3cret", out)
        self.assertIn(f"FYERS_REDIRECT_URI={ENV['FYERS_REDIRECT_URI']}", out)
        self.assertIn("FYERS_REFRESH_TOKEN=RT", out)
        self.assertIn("FYERS_PIN=", out)

    def test_prints_the_access_token(self):
        """Since 2026-11-02 the access token is the stored credential.

        Fyers disabled the refresh-token endpoint, so there is nothing to
        refresh it from: the daily browser login hands over an access token
        that lives until 6:30 AM, and that token has to reach the sops file.
        """
        rc, out = self._run(["--code", "abc123"])
        self.assertEqual(rc, 0)
        self.assertIn("FYERS_ACCESS_TOKEN=AT", out)

    def test_ends_with_the_command_that_stores_the_block(self):
        """The last line must be runnable — a crash here hides the path."""
        rc, out = self._run(["--code", "abc123"])
        self.assertEqual(rc, 0)
        self.assertIn("sops", out)
        self.assertIn("/Work/.secrets/sops/fyers.env", out)


if __name__ == "__main__":
    unittest.main()
