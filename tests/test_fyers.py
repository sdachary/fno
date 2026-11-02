"""Tests for the Fyers client.

There are no credentials yet, so every request shape is pinned against a fake
transport. The suite aims at the places where a wrong answer would be *quiet*
rather than loud: an error body read as data, a refresh that silently drops the
PIN, a missing token that turns into a downstream unauthenticated call, and the
`cont_flag` / `date_format` parameters whose misspelling changes the window
without changing the status code.
"""

from __future__ import annotations

import json
import unittest

from fno import fyers


class Fake:
    """A transport that records every call and replays queued responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, method, url, *, headers=None, body=None, **kw):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        status, payload = self.responses.pop(0)
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return status, text


def _creds(**kw):
    base = dict(
        client_id="APP-100",
        secret_id="s3cret",
        redirect_uri="http://127.0.0.1:8080/cb",
    )
    base.update(kw)
    return fyers.Credentials(**base)


class TestAppHash(unittest.TestCase):
    def test_hash_matches_fyers_recipe(self):
        import hashlib

        c = _creds()
        expected = hashlib.sha256(b"APP-100:s3cret").hexdigest()
        self.assertEqual(c.app_id_hash(), expected)


class TestAuthUrl(unittest.TestCase):
    def test_url_targets_the_api_base_with_the_four_params(self):
        url = fyers.auth_url("APP-100", "http://127.0.0.1:8080/cb", state="fno")
        self.assertTrue(url.startswith(fyers.API + "/generate-authcode?"))
        self.assertIn("client_id=APP-100", url)
        self.assertIn("response_type=code", url)
        self.assertIn("state=fno", url)
        # The redirect URI is percent-encoded, not concatenated raw.
        self.assertIn("redirect_uri=http%3A%2F%2F127.0.0.1%3A8080%2Fcb", url)


class TestParseAuthCode(unittest.TestCase):
    def test_bare_code_passes_through(self):
        self.assertEqual(fyers.parse_auth_code("  abc123  "), "abc123")

    def test_full_redirect_url_yields_the_code(self):
        pasted = "http://127.0.0.1:8080/cb?auth_code=xyz789&state=fno"
        self.assertEqual(fyers.parse_auth_code(pasted), "xyz789")

    def test_code_parameter_name_also_accepted(self):
        self.assertEqual(fyers.parse_auth_code("http://x/cb?code=qqq"), "qqq")


class TestExchangeAuthCode(unittest.TestCase):
    def test_posts_the_documented_body_and_returns_tokens(self):
        fake = Fake((200, {"s": "ok", "access_token": "AT", "refresh_token": "RT"}))
        tokens = fyers.exchange_auth_code(_creds(), "thecode", transport=fake)
        self.assertEqual(tokens.access_token, "AT")
        self.assertEqual(tokens.refresh_token, "RT")

        call = fake.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], fyers.API + "/validate-authcode")
        self.assertEqual(call["body"]["grant_type"], "authorization_code")
        self.assertEqual(call["body"]["code"], "thecode")
        self.assertEqual(call["body"]["appIdHash"], _creds().app_id_hash())

    def test_missing_access_token_is_an_error_not_an_empty_success(self):
        fake = Fake((200, {"s": "ok", "refresh_token": "RT"}))
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.exchange_auth_code(_creds(), "c", transport=fake)
        self.assertEqual(ctx.exception.code, -1)


class TestRefresh(unittest.TestCase):
    def test_sends_the_pin_and_returns_a_rotated_token(self):
        fake = Fake((200, {"s": "ok", "access_token": "AT2", "refresh_token": "RT2"}))
        tokens = fyers.refresh_access_token(
            _creds(refresh_token="RT", pin="1234"), transport=fake
        )
        self.assertEqual(tokens.access_token, "AT2")
        self.assertEqual(tokens.refresh_token, "RT2")

        body = fake.calls[0]["body"]
        self.assertEqual(body["grant_type"], "refresh_token")
        self.assertEqual(body["refresh_token"], "RT")
        self.assertEqual(body["pin"], "1234")
        self.assertEqual(body["appIdHash"], _creds().app_id_hash())

    def test_no_rotation_leaves_the_refresh_token_empty(self):
        fake = Fake((200, {"s": "ok", "access_token": "AT2"}))
        tokens = fyers.refresh_access_token(
            _creds(refresh_token="RT", pin="1234"), transport=fake
        )
        self.assertEqual(tokens.refresh_token, "")

    def test_missing_pin_fails_before_any_request(self):
        """The PIN requirement is Fyers', and it is verified live. A refresh that
        forgot the PIN must fail here, not as a confusing broker error."""
        fake = Fake()
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.refresh_access_token(_creds(refresh_token="RT"), transport=fake)
        self.assertEqual(ctx.exception.code, fyers.ERR_NEED_PIN)
        self.assertEqual(fake.calls, [])

    def test_missing_refresh_token_fails_before_any_request(self):
        fake = Fake()
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.refresh_access_token(_creds(pin="1234"), transport=fake)
        self.assertEqual(ctx.exception.code, fyers.ERR_BAD_REFRESH_TOKEN)
        self.assertEqual(fake.calls, [])


class TestErrorContract(unittest.TestCase):
    def test_http_200_with_error_body_raises(self):
        """Fyers answers `-16 Could not authenticate the user` with HTTP 200. A
        caller reading that as data would render a NO_TRADE and blame the market.
        """
        fake = Fake((200, {"s": "error", "code": -16, "message": "Could not authenticate the user"}))
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.exchange_auth_code(_creds(), "c", transport=fake)
        self.assertEqual(ctx.exception.code, -16)
        self.assertEqual(ctx.exception.status, 200)

    def test_http_error_status_with_body_raises_and_keeps_status(self):
        fake = Fake((401, {"s": "error", "code": -15, "message": "Please provide valid token"}))
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.exchange_auth_code(_creds(), "c", transport=fake)
        self.assertEqual(ctx.exception.code, -15)
        self.assertEqual(ctx.exception.status, 401)

    def test_non_json_body_raises_rather_than_parsing(self):
        fake = Fake((502, "<html>bad gateway</html>"))
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.exchange_auth_code(_creds(), "c", transport=fake)
        self.assertEqual(ctx.exception.code, -1)


class TestCredentialsFromEnv(unittest.TestCase):
    def test_reads_all_five_and_optional_two(self):
        env = {
            "FYERS_CLIENT_ID": "A",
            "FYERS_SECRET_ID": "B",
            "FYERS_REDIRECT_URI": "http://cb",
            "FYERS_REFRESH_TOKEN": "RT",
            "FYERS_PIN": "9999",
        }
        c = fyers.Credentials.from_env(env)
        self.assertEqual(c.client_id, "A")
        self.assertEqual(c.pin, "9999")
        self.assertEqual(c.refresh_token, "RT")

    def test_refresh_and_pin_default_to_none(self):
        c = fyers.Credentials.from_env(
            {"FYERS_CLIENT_ID": "A", "FYERS_SECRET_ID": "B", "FYERS_REDIRECT_URI": "u"}
        )
        self.assertIsNone(c.refresh_token)
        self.assertIsNone(c.pin)
        self.assertIsNone(c.access_token)

    def test_access_token_is_read_from_the_environment(self):
        """Since 2026-11-02 it is the stored credential: refresh is disabled."""
        c = fyers.Credentials.from_env(
            {
                "FYERS_CLIENT_ID": "A",
                "FYERS_SECRET_ID": "B",
                "FYERS_REDIRECT_URI": "u",
                "FYERS_ACCESS_TOKEN": "AT",
            }
        )
        self.assertEqual(c.access_token, "AT")

    def test_missing_required_variable_fails_loudly(self):
        with self.assertRaises(fyers.FyersError):
            fyers.Credentials.from_env({"FYERS_CLIENT_ID": "A", "FYERS_SECRET_ID": "B"})


class TestClientRequests(unittest.TestCase):
    def test_history_uses_cont_flag_and_the_data_base(self):
        fake = Fake((200, {"s": "ok", "candles": [[1, 2, 3, 4, 5, 6]]}))
        client = fyers.FyersClient("APP-100", "AT", transport=fake)
        payload = client.history(
            "NSE:NIFTY50-INDEX",
            resolution="D",
            range_from="2024-07-08",
            range_to="2024-07-12",
        )
        self.assertEqual(fyers.candle_rows(payload), [[1, 2, 3, 4, 5, 6]])

        url = fake.calls[0]["url"]
        self.assertTrue(url.startswith(fyers.DATA_API + "/history?"))
        self.assertIn("cont_flag=1", url)
        self.assertIn("date_format=1", url)

    def test_authorization_header_is_client_id_colon_token(self):
        fake = Fake((200, {"s": "ok", "candles": []}))
        fyers.FyersClient("APP-100", "AT", transport=fake).history(
            "NSE:NIFTY50-INDEX", range_from="2024-07-08", range_to="2024-07-09"
        )
        headers = fake.calls[0]["headers"]
        self.assertEqual(headers["Authorization"], "APP-100:AT")
        self.assertEqual(headers["version"], "3")

    def test_option_chain_omits_a_missing_timestamp(self):
        fake = Fake((200, {"s": "ok", "data": {}}))
        fyers.FyersClient("APP-100", "AT", transport=fake).option_chain(strikecount=5)
        url = fake.calls[0]["url"]
        self.assertTrue(url.startswith(fyers.DATA_API + "/options-chain-v3?"))
        self.assertIn("strikecount=5", url)
        self.assertNotIn("timestamp", url)

    def test_expired_fno_paths_are_the_expired_ones(self):
        fake = Fake(
            (200, {"s": "ok"}),
            (200, {"s": "ok"}),
            (200, {"s": "ok"}),
        )
        client = fyers.FyersClient("APP-100", "AT", transport=fake)
        client.expiry_dates(range_from="2024-07-01", range_to="2024-12-31")
        client.underlying_symbols("NSE:NIFTY50-INDEX", "2024-07-25")
        client.fno_history("NSE:NIFTY24JUL22500CE", range_from="2024-07-01", range_to="2024-07-25")

        urls = [c["url"] for c in fake.calls]
        self.assertIn("/data/history/fno/expired/expiry-dates", urls[0])
        self.assertIn("/data/history/fno/expired/underlying-symbols", urls[1])
        self.assertIn("/data/history/fno/expired/historical-data", urls[2])
        self.assertIn("include_greeks=1", urls[2])

    def test_client_surfaces_the_error_code(self):
        fake = Fake((200, {"s": "error", "code": -16, "message": "Could not authenticate the user"}))
        with self.assertRaises(fyers.FyersError) as ctx:
            fyers.FyersClient("APP-100", "AT", transport=fake).history(
                "NSE:NIFTY50-INDEX", range_from="2024-07-08", range_to="2024-07-09"
            )
        self.assertEqual(ctx.exception.code, -16)


class TestCandleRows(unittest.TestCase):
    def test_missing_or_wrong_typed_candles_become_empty(self):
        self.assertEqual(fyers.candle_rows({}), [])
        self.assertEqual(fyers.candle_rows({"candles": None}), [])
        self.assertEqual(fyers.candle_rows({"candles": "nope"}), [])
        self.assertEqual(fyers.candle_rows({"candles": [[1, 2]]}), [[1, 2]])


class TestUserAgent(unittest.TestCase):
    """Cloudflare bans urllib's default User-Agent with 403 / error 1010.

    Without this header every Fyers call fails before the broker sees it, and
    the failure reads like a bad credential. The transport is the only place
    that can fix it, so it is pinned here.
    """

    class _Response:
        status = 200

        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def _request_for(self, headers=None):
        from unittest import mock

        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["req"] = req
            return TestUserAgent._Response()

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            fyers._urllib_transport("GET", "https://example.invalid/x", headers=headers)
        return captured["req"]

    def test_transport_sends_a_user_agent(self):
        req = self._request_for()
        self.assertEqual(req.get_header("User-agent"), fyers.USER_AGENT)
        self.assertNotIn("Python-urllib", req.get_header("User-agent"))

    def test_a_caller_supplied_user_agent_wins(self):
        req = self._request_for(headers={"User-Agent": "caller/1.0"})
        self.assertEqual(req.get_header("User-agent"), "caller/1.0")


if __name__ == "__main__":
    unittest.main()
