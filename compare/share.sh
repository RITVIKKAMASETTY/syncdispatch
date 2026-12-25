#!/usr/bin/env bash
# Public link for phones (the QR code on the Track page and dashboard).
# Builds the web app, serves it on :5181 with /api proxied to the API on :8100, and opens a tunnel:
# Cloudflare quick tunnel if `cloudflared` is installed (no account, no warning page), otherwise ngrok.
# The public URL goes to .share-url, which GET /api/share hands to the QR code. Ctrl-C closes everything.
# Run it next to ./dev.sh (the API must be running).
set -euo pipefail
cd "$(dirname "$0")"
LOG=.share.log
rm -f .share-url "$LOG"
cleanup() { kill ${WEB:-} ${TUN:-} 2>/dev/null || true; rm -f .share-url; }
trap cleanup EXIT INT TERM

curl -sf http://127.0.0.1:8100/api/health >/dev/null || { echo "Start ./dev.sh first (API on :8100 is not answering)."; exit 1; }
echo "Building the web app for phones…"
(cd frontend && npx vite build >/dev/null)
(cd frontend && exec npx vite preview --port 5181 --strictPort >/dev/null 2>&1) & WEB=$!

if command -v cloudflared >/dev/null; then
  cloudflared tunnel --no-autoupdate --url http://localhost:5181 >"$LOG" 2>&1 & TUN=$!
  for _ in $(seq 1 60); do
    URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$LOG" | head -1 || true)
    [ -n "$URL" ] && break; sleep 1
  done
elif command -v ngrok >/dev/null; then
  ngrok http 5181 --log stdout >"$LOG" 2>&1 & TUN=$!
  for _ in $(seq 1 30); do
    URL=$(curl -s http://127.0.0.1:4040/api/tunnels | grep -o '"public_url":"https://[^"]*' | head -1 | cut -d'"' -f4 || true)
    [ -n "$URL" ] && break; sleep 1
  done
else
  echo "Install a tunnel first: brew install cloudflared"; exit 1
fi
[ -n "${URL:-}" ] || { echo "The tunnel did not give a URL; see $LOG"; exit 1; }
echo "$URL" > .share-url
echo
echo "  Phones can open: $URL"
echo "  The QR codes in the app now point there. Ctrl-C to stop sharing."
wait $TUN
