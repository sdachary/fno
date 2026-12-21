#!/usr/bin/env python3
"""
Fyers Login Helper - Initiates OAuth flow and stores access token.

This script helps with the daily Fyers login (required since SEBI disabled refresh tokens).
Can be triggered via:
1. Web: Cloudflare Worker /api/fyers/auth (mobile-friendly)
2. Telegram: Bot command to send auth URL
3. CLI: Run this script directly

The access token expires at 06:30 IST daily. Owner must login once per trading day.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import webbrowser
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Load secrets from environment or .env file
def load_secrets():
    secrets = {}
    # Try .env file first
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                secrets[k.strip()] = v.strip()
    # Override with environment variables
    for key in ["FYERS_CLIENT_ID", "FYERS_SECRET_KEY", "FYERS_REDIRECT_URI", 
                "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]:
        if key in os.environ:
            secrets[key] = os.environ[key]
    return secrets

SECRETS = load_secrets()

FYERS_AUTH_URL = "https://api-t1.fyers.in/api/v3/generate-authcode"
FYERS_TOKEN_URL = "https://api-t1.fyers.in/api/v3/validate-authcode"
IST_OFFSET = timedelta(hours=5, minutes=30)

def get_expiry_ist():
    """Get next 06:30 IST as UTC timestamp."""
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc + IST_OFFSET
    # Next 06:30 IST
    target_ist = now_ist.replace(hour=6, minute=30, second=0, microsecond=0)
    if now_ist >= target_ist:
        target_ist += timedelta(days=1)
    return target_ist - IST_OFFSET

async def send_telegram(message: str):
    """Send message via Telegram bot."""
    bot_token = SECRETS.get("TELEGRAM_BOT_TOKEN")
    chat_id = SECRETS.get("TELEGRAM_CHAT_ID")
    if not bot_token or not chat_id:
        print("Telegram not configured")
        return
    
    async with httpx.AsyncClient() as client:
        await client.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": message, "parse_mode": "Markdown"}
        )

def generate_auth_url(state: str = None) -> tuple[str, str]:
    """Generate Fyers auth URL with PKCE."""
    import secrets
    import hashlib
    import base64
    
    code_verifier = secrets.token_urlsafe(32)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).decode().rstrip("=")
    
    state = state or secrets.token_urlsafe(16)
    
    params = {
        "client_id": SECRETS["FYERS_CLIENT_ID"],
        "redirect_uri": SECRETS["FYERS_REDIRECT_URI"],
        "response_type": "code",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    
    auth_url = f"{FYERS_AUTH_URL}?{urlencode(params)}"
    return auth_url, code_verifier

async def exchange_code_for_token(auth_code: str, code_verifier: str, state: str) -> dict:
    """Exchange authorization code for access token."""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            FYERS_TOKEN_URL,
            json={
                "grant_type": "authorization_code",
                "appIdHash": SECRETS["FYERS_SECRET_KEY"],
                "code": auth_code,
                "code_verifier": code_verifier,
                "state": state,
            },
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return resp.json()

def save_token_to_sops(token_data: dict):
    """Save access token to sops-encrypted file."""
    import subprocess
    
    # Create token file
    token_file = Path(__file__).resolve().parents[1] / "Work/.secrets/sops/fyers.env"
    token_file.parent.mkdir(parents=True, exist_ok=True)
    
    expires_at = get_expiry_ist()
    content = f"""# Fyers Access Token - Auto-generated
# Expires at 06:30 IST: {expires_at.isoformat()}
FYERS_ACCESS_TOKEN={token_data['access_token']}
FYERS_TOKEN_EXPIRY={expires_at.isoformat()}
"""
    if token_data.get("refresh_token"):
        content += f"FYERS_REFRESH_TOKEN={token_data['refresh_token']}\n"
    
    token_file.write_text(content)
    
    # Encrypt with sops
    try:
        subprocess.run(["sops", "-e", "-i", str(token_file)], check=True)
        print(f"✅ Token saved and encrypted: {token_file}")
    except (subprocess.CalledProcessError, FileNotFoundError):
        print(f"⚠️  Token saved but NOT encrypted (sops not available): {token_file}")

async def main():
    parser = argparse.ArgumentParser(description="Fyers Login Helper")
    parser.add_argument("--web", action="store_true", help="Print auth URL for web/Telegram")
    parser.add_argument("--telegram", action="store_true", help="Send auth URL via Telegram")
    parser.add_argument("--open", action="store_true", help="Open auth URL in browser")
    parser.add_argument("--code", help="Exchange auth code for token (from callback)")
    parser.add_argument("--state", help="State parameter (required with --code)")
    parser.add_argument("--verifier", help="Code verifier (required with --code)")
    parser.add_argument("--status", action="store_true", help="Check token status")
    args = parser.parse_args()

    if args.status:
        # Check if token exists and is valid
        token_file = Path(__file__).resolve().parents[1] / "Work/.secrets/sops/fyers.env"
        if token_file.exists():
            import subprocess
            try:
                result = subprocess.run(["sops", "-d", str(token_file)], 
                                      capture_output=True, text=True, check=True)
                for line in result.stdout.splitlines():
                    if line.startswith("FYERS_TOKEN_EXPIRY="):
                        expiry = datetime.fromisoformat(line.split("=", 1)[1])
                        now = datetime.now(timezone.utc)
                        if now < expiry:
                            print(f"✅ Token VALID until {expiry.isoformat()} ({(expiry - now).total_seconds()/3600:.1f}h)")
                        else:
                            print(f"❌ Token EXPIRED at {expiry.isoformat()}")
                        break
            except Exception:
                print("❓ Token file exists but couldn't decrypt")
        else:
            print("❌ No token file found")
        return

    if args.code and args.state and args.verifier:
        # Exchange code for token (called from callback)
        print("Exchanging auth code for token...")
        try:
            token_data = await exchange_code_for_token(args.code, args.verifier, args.state)
            if token_data.get("s") == "ok" and token_data.get("access_token"):
                save_token_to_sops(token_data)
                expiry = get_expiry_ist()
                print(f"✅ Login successful! Token valid until {expiry.isoformat()}")
                
                # Notify via Telegram
                await send_telegram(
                    f"✅ *Fyers Login Successful*\n"
                    f"Token expires: {expiry.strftime('%Y-%m-%d %H:%M IST')}\n"
                    f"Daily computation will run on schedule."
                )
            else:
                print(f"❌ Token exchange failed: {token_data}")
        except Exception as e:
            print(f"❌ Error: {e}")
        return

    # Generate auth URL
    auth_url, code_verifier = generate_auth_url()
    
    # Store verifier for later exchange (in memory for CLI, or pass via state)
    # For web/Telegram, we'll include verifier in state
    import base64
    state_data = base64.urlsafe_b64encode(f"{code_verifier}:{datetime.now(timezone.utc).isoformat()}".encode()).decode().rstrip("=")
    auth_url_with_verifier = auth_url.replace(f"state={state_data.split(':')[0]}", f"state={state_data}")
    
    if args.web:
        print(auth_url_with_verifier)
        return
    
    if args.telegram:
        message = (
            f"🔐 *Fyers Daily Login Required*\n\n"
            f"Click to login: [Fyers OAuth]({auth_url_with_verifier})\n\n"
            f"⏰ Token expires at 06:30 IST tomorrow\n"
            f"🤖 After login, computation runs automatically"
        )
        await send_telegram(message)
        print("✅ Auth URL sent via Telegram")
        return
    
    if args.open:
        print(f"Opening: {auth_url_with_verifier}")
        webbrowser.open(auth_url_with_verifier)
        print("Waiting for callback... (check Cloudflare Worker /api/fyers/callback)")
        return
    
    # Default: print URL
    print(f"\n🔐 Fyers Login URL:\n{auth_url_with_verifier}\n")
    print("Open this URL in your browser to complete login.")
    print("After login, you'll be redirected to the callback handler.")


if __name__ == "__main__":
    asyncio.run(main())