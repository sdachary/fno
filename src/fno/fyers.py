"""Fyers API v3 client — read-only.

This is the second data source. The first (`nse.py`) is a plain file fetcher for
the free bhavcopy archive, which NSE stopped publishing after 2024-07-05. Every
session after that date exists only through this API, so Fyers is load bearing
for the forward paper window, not merely preferred.

Three properties are deliberate, each because the alternative is a silent
failure:

- **Read-only, and there is no order path.** One cannot be added by accident
  here: the module never imports an order endpoint. The owner places trades by
  hand, so an order method would be an unused loaded gun in the same file the
  nightly job runs.
- **An error is raised, never returned.** Fyers answers some failures with HTTP
  200 and a body of `{"s": "error", "code": -16, ...}`. A caller that reads the
  body as data would treat "could not authenticate" as an empty result, and an
  empty result is how this project's page renders a quiet NO_TRADE. So every
  non-`ok` shape becomes a `FyersError` carrying the broker's own code.
- **The transport is injectable.** Credentials do not exist yet, so the whole
  flow is exercised in tests against a fake transport. That is the only way to
  prove the request shapes before the first real call.

Verified against the live API on 2026-10-15, not from memory: the auth and data
bases below, the endpoint paths, `appIdHash = sha256("appId:secret")`, that every
data endpoint rejects an unauthenticated call (`-16`, `-15`), and — the one that
shapes the token design — that **refreshing requires the account PIN**.
`validate-refresh-token` without a `pin` answers `-502 "Please provide your valid
pin"`; with one it moves on to `-501 "Please provide valid refresh token"`. The
official SDK never implements refresh, so this cannot be copied from it.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

# Two bases. Auth lives on /api/v3, market data on /data. Mixing them is a 404
# rather than an auth error, so they are named rather than concatenated inline.
API = "https://api-t1.fyers.in/api/v3"
DATA_API = "https://api-t1.fyers.in/data"

# Auth
AUTH_CODE_PATH = "/generate-authcode"
ACCESS_TOKEN_PATH = "/validate-authcode"
REFRESH_TOKEN_PATH = "/validate-refresh-token"

# Data
HISTORY_PATH = "/history"
OPTION_CHAIN_PATH = "/options-chain-v3"
QUOTES_PATH = "/quotes"
DEPTH_PATH = "/depth"
# Expired F&O: the only route to a chain for a date after the bhavcopy cutoff.
EXPIRY_DATES_PATH = "/history/fno/expired/expiry-dates"
UNDERLYING_SYMBOLS_PATH = "/history/fno/expired/underlying-symbols"
FNO_HISTORY_PATH = "/history/fno/expired/historical-data"

NIFTY = "NSE:NIFTY50-INDEX"

# The API version header. v3 rejects a request without it.
VERSION = "3"

# urllib sends "Python-urllib/3.x" by default, and Cloudflare — which fronts
# api-t1.fyers.in — bans that signature with HTTP 403 "error code: 1010". The
# broker never sees the request, so the failure looks like a bad credential or a
# bad auth code when it is neither. Measured 2026-11-02: the same POST returns
# 403 HTML under the urllib default and Fyers' own JSON "-437 invalid auth
# code" under any other agent string.
USER_AGENT = "fno-research/1.0"

# Fyers' own auth error codes, named because the job's messages quote them.
ERR_UNAUTHENTICATED = -16
ERR_INVALID_TOKEN = -15
ERR_NEED_PIN = -502
ERR_BAD_REFRESH_TOKEN = -501

Transport = Callable[..., tuple[int, str]]


class FyersError(RuntimeError):
    """A broker error, carrying Fyers' own code so callers can branch on it.

    `code` is Fyers' numeric code (`-16`, `-501`, ...) or `-1` for a response
    that was not JSON at all. `status` is the HTTP status, kept because a 401
    with a token-shaped body and a 500 are different failures.
    """

    def __init__(self, code: int, message: str, status: int | None = None):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(f"Fyers error {code}: {message}")


@dataclass(frozen=True)
class Tokens:
    """What the auth flow returns. Both are secrets; never log either."""

    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class Credentials:
    """Everything the flow needs, read from the environment.

    `refresh_token` and `pin` are optional because the one-time code exchange
    does not have them yet; the unattended refresh does. `pin` is the account's
    trading PIN and is exactly as sensitive as the password — it is here because
    Fyers requires it to refresh, and there is no way around that.

    `access_token` is the credential the data calls actually use. It became a
    stored secret rather than a throwaway on 2026-11-02: Fyers disabled the
    refresh-token endpoint ("Refresh token API is currently disabled to comply
    with SEBI regulations", verified live) and the docs now say access tokens
    expire daily at 6:30 AM. So the owner logs in once per trading day and the
    token lives in the sops file until it does not.
    """

    client_id: str
    secret_id: str
    redirect_uri: str
    refresh_token: str | None = None
    pin: str | None = None
    access_token: str | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Credentials":
        import os

        e = os.environ if env is None else env

        def need(name: str) -> str:
            val = e.get(name)
            if not val:
                raise FyersError(-1, f"missing environment variable {name}")
            return val

        return cls(
            client_id=need("FYERS_CLIENT_ID"),
            secret_id=need("FYERS_SECRET_ID"),
            redirect_uri=need("FYERS_REDIRECT_URI"),
            refresh_token=e.get("FYERS_REFRESH_TOKEN") or None,
            pin=e.get("FYERS_PIN") or None,
            access_token=e.get("FYERS_ACCESS_TOKEN") or None,
        )

    def app_id_hash(self) -> str:
        """sha256 of "client_id:secret_id" — Fyers' own recipe.

        Not a signature and not a secret in transit: it is a stable app
        fingerprint the broker compares against the app record.
        """
        return hashlib.sha256(f"{self.client_id}:{self.secret_id}".encode()).hexdigest()


def auth_url(client_id: str, redirect_uri: str, *, state: str = "fno") -> str:
    """The URL to open in a browser to receive an auth_code.

    `state` is round-tripped untouched; it exists so the redirect can be matched
    to the request rather than trusted blindly.
    """
    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
        }
    )
    return f"{API}{AUTH_CODE_PATH}?{params}"


def parse_auth_code(pasted: str) -> str:
    """Extract the auth_code from whatever the owner pastes back.

    The browser lands on the redirect URI with `auth_code=...` (and `state`) in
    the query string, but the owner will just as often paste only the code. Both
    are accepted so the redirect URI stays the owner's choice — the login step
    must not dictate where the browser is allowed to land.
    """
    pasted = pasted.strip()
    if "auth_code=" in pasted or "code=" in pasted:
        query = urllib.parse.urlparse(pasted).query or pasted.split("?", 1)[-1]
        params = urllib.parse.parse_qs(query)
        for key in ("auth_code", "code"):
            if params.get(key):
                return params[key][0]
    return pasted


def _urllib_transport(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> tuple[int, str]:
    """The default transport: stdlib urllib, no dependency.

    Returns (status, text) instead of raising on HTTP error, so the caller sees
    the broker's JSON error body rather than an opaque exception. A 4xx from
    Fyers still carries a useful `code`.
    """
    data = None if body is None else json.dumps(body).encode()
    hdrs = dict(headers or {})
    if not any(k.lower() == "user-agent" for k in hdrs):
        hdrs["User-Agent"] = USER_AGENT
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _call(
    transport: Transport,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One request, with Fyers' two error shapes collapsed into one exception."""
    status, text = transport(method, url, headers=headers, body=body)
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        raise FyersError(-1, f"non-JSON response (HTTP {status}): {text[:200]}", status)
    if not isinstance(payload, dict):
        raise FyersError(-1, f"unexpected response type (HTTP {status})", status)
    if status >= 400 or payload.get("s") == "error":
        raise FyersError(int(payload.get("code", -1)), str(payload.get("message", "")), status)
    return payload


def exchange_auth_code(
    creds: Credentials, auth_code: str, *, transport: Transport | None = None
) -> Tokens:
    """Trade a one-time auth_code for an access token and a refresh token."""
    transport = transport or _urllib_transport
    payload = _call(
        transport,
        "POST",
        f"{API}{ACCESS_TOKEN_PATH}",
        headers={"Content-Type": "application/json"},
        body={
            "grant_type": "authorization_code",
            "appIdHash": creds.app_id_hash(),
            "code": auth_code,
        },
    )
    return _tokens_from(payload)


def refresh_access_token(
    creds: Credentials, *, transport: Transport | None = None
) -> Tokens:
    """Renew the access token from the stored refresh token.

    Requires the account PIN. If the response carries a rotated refresh token it
    is returned; the caller decides whether to persist it. A refusal here means
    the ~15-day refresh window lapsed and the owner must run the browser login
    again — the job must then report NO_TRADE naming that, never invent a quote.

    **As of 2026-11-02 this endpoint answers `{"code": -16, "message": "Refresh
    token API is currently disabled to comply with SEBI regulations."}`** for a
    real app, real refresh token and real PIN — verified live, and the same
    endpoint answered `-502 "Please provide your valid pin"` on 2026-10-15, so
    it was switched off in between. The v3 docs no longer list a refresh-token
    endpoint at all and say only that access tokens expire daily at 6:30 AM.
    The function stays because it is the right shape if Fyers ever re-enables
    it, and because its refusal is the one that must fail closed.
    """
    if not creds.refresh_token:
        raise FyersError(ERR_BAD_REFRESH_TOKEN, "no refresh token stored")
    if not creds.pin:
        raise FyersError(ERR_NEED_PIN, "refresh requires the account PIN (FYERS_PIN)")
    transport = transport or _urllib_transport
    payload = _call(
        transport,
        "POST",
        f"{API}{REFRESH_TOKEN_PATH}",
        headers={"Content-Type": "application/json"},
        body={
            "grant_type": "refresh_token",
            "appIdHash": creds.app_id_hash(),
            "refresh_token": creds.refresh_token,
            "pin": creds.pin,
        },
    )
    return _tokens_from(payload)


def _tokens_from(payload: dict[str, Any]) -> Tokens:
    """Pull the two tokens out, refusing a half-answer.

    A response without an access token is a failure however it is shaped, and
    falling back to "no token" would push the failure downstream to a request
    that then fails as unauthenticated — the same error, one call later, with a
    worse message.
    """
    access = payload.get("access_token")
    if not access:
        raise FyersError(int(payload.get("code", -1)), "response carried no access token")
    # The refresh token is absent on a renewal that does not rotate it.
    return Tokens(access_token=access, refresh_token=payload.get("refresh_token") or "")


class FyersClient:
    """An authenticated, read-only view of the market.

    Holds one access token and the client id, and builds the `client_id:token`
    Authorization header every data call needs.
    """

    def __init__(
        self,
        client_id: str,
        access_token: str,
        *,
        transport: Transport | None = None,
    ):
        self.client_id = client_id
        self.access_token = access_token
        self.transport = transport or _urllib_transport

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        clean = {k: v for k, v in params.items() if v is not None}
        url = f"{DATA_API}{path}?{urllib.parse.urlencode(clean)}"
        return _call(
            self.transport,
            "GET",
            url,
            headers={
                "Authorization": f"{self.client_id}:{self.access_token}",
                "Content-Type": "application/json",
                "version": VERSION,
            },
        )

    def history(
        self,
        symbol: str,
        *,
        resolution: str = "D",
        range_from: str,
        range_to: str,
        date_format: int = 1,
        cont_flag: int = 1,
        oi_flag: int = 0,
    ) -> dict[str, Any]:
        """Candles for a symbol. `date_format=1` means 'yyyy-mm-dd' dates.

        Note the field is `cont_flag`, not `continuous`. `oi_flag=1` adds open
        interest to the candle rows.
        """
        return self._get(
            HISTORY_PATH,
            {
                "symbol": symbol,
                "resolution": resolution,
                "date_format": date_format,
                "range_from": range_from,
                "range_to": range_to,
                "cont_flag": cont_flag,
                "oi_flag": oi_flag,
            },
        )

    def option_chain(
        self,
        symbol: str = NIFTY,
        *,
        strikecount: int = 15,
        timestamp: int | None = None,
        greeks: int = 1,
    ) -> dict[str, Any]:
        """The live option chain: bid, ask, OI, volume, IV and greeks in one call.

        `strikecount` is strikes per side, so 15 returns 1 index + 15 ITM + 1 ATM
        + 15 OTM. `timestamp` selects an expiry; omit it for the current one.
        """
        return self._get(
            OPTION_CHAIN_PATH,
            {
                "symbol": symbol,
                "strikecount": strikecount,
                "timestamp": timestamp,
                "greeks": greeks,
            },
        )

    def expiry_dates(
        self,
        symbol: str = NIFTY,
        *,
        range_from: str,
        range_to: str,
        date_format: int = 1,
    ) -> dict[str, Any]:
        """Expiry dates that existed for a symbol in a window — expired F&O."""
        return self._get(
            EXPIRY_DATES_PATH,
            {
                "symbol": symbol,
                "range_from": range_from,
                "range_to": range_to,
                "date_format": date_format,
            },
        )

    def underlying_symbols(self, symbol: str, expiry_date: str) -> dict[str, Any]:
        """Every contract that expired on `expiry_date`, futures and options."""
        return self._get(
            UNDERLYING_SYMBOLS_PATH, {"symbol": symbol, "expiry_date": expiry_date}
        )

    def fno_history(
        self,
        symbol: str,
        *,
        resolution: str = "D",
        range_from: str,
        range_to: str,
        date_format: int = 1,
        include_oi: int = 1,
        include_greeks: int = 1,
    ) -> dict[str, Any]:
        """Candles for an *expired* contract, with OI and greeks.

        This is the route to a chain for any session after 2024-07-05: the
        bhavcopy is gone but the expired contract is still queryable. The symbol
        is the expired contract (`NSE:NIFTY24NOV22500CE`), not the index.
        """
        return self._get(
            FNO_HISTORY_PATH,
            {
                "symbol": symbol,
                "resolution": resolution,
                "date_format": date_format,
                "range_from": range_from,
                "range_to": range_to,
                "include_oi": include_oi,
                "include_greeks": include_greeks,
            },
        )


def candle_rows(payload: dict[str, Any]) -> list[list[Any]]:
    """The candle list from a history payload, or an empty list.

    Kept separate from the request because a day with no trades and a malformed
    response both look like "no candles" at the call site; separating them lets
    the caller log which one it saw.
    """
    candles = payload.get("candles")
    return candles if isinstance(candles, list) else []
