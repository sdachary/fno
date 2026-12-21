#!/usr/bin/env bash
set -euo pipefail
# One-time Cloudflare setup for fno (Pages + KV + R2).
# Requires: wrangler logged in (`wrangler login`) and CLOUDFLARE_ACCOUNT_ID set.

PROJECT="${1:-fno-signals}"
BUCKET="${2:-fno-data}"

echo "==> Creating R2 bucket: $BUCKET"
wrangler r2 bucket create "$BUCKET" || true

echo "==> Creating KV namespace: ${PROJECT}-signals"
wrangler kv namespace create SIGNALS_KV || true
wrangler kv namespace create SIGNALS_KV --preview || true

echo ""
echo "Next (manual, one-time, in Cloudflare Pages dashboard for project '$PROJECT'):"
echo "  Settings > Functions > Bindings:"
echo "    - KV namespace binding: SIGNALS_KV  -> <id printed above>"
echo "    - R2 bucket binding:    DATA_BUCKET -> $BUCKET"
echo "  Settings > Environment variables / Secrets:"
echo "    - FYERS_APP_ID, FYERS_SECRET, GITHUB_TOKEN, GITHUB_REPO"
echo "    - TELEGRAM_BOT_TOKEN, AUTHORIZED_USERS (comma-separated Telegram user IDs)"
echo "    - OPENROUTER_API_KEY (optional)"
echo "  Settings > Builds & deployments:"
echo "    - Build output directory: web (already in wrangler.toml)"
echo ""
echo "GitHub repo secrets (for Actions publish):"
echo "    CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, CF_KV_NAMESPACE_ID"
echo "  GitHub repo vars (optional):"
echo "    CF_R2_BUCKET=$BUCKET, FNO_CAPITAL=100000, FNO_RISK_PCT=0.0085, FNO_STRATEGY=momentum"
echo ""
echo "Telegram webhook (after Pages deploy):"
echo "  curl -X POST \"https://api.telegram.org/bot\$TELEGRAM_BOT_TOKEN/setWebhook\" \\"
echo "    -d '{\"url\":\"https://<your-pages-domain>/api/telegram\"}'"
