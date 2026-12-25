#!/usr/bin/env bash
# Public link for phones (the QR code on the Track page and dashboard).
# Builds the web app, serves it on :5181 with /api proxied to the API on :8100, and opens a tunnel:
# Cloudflare quick tunnel if `cloudflared` is installed (no account, no warning page), otherwise ngrok.
# The public URL goes to .share-url, which GET /api/share hands to the QR code. Ctrl-C closes everything.
# Run it next to ./dev.sh (the API must be running).
# Hosted site (Vercel): with HS_REDIS_URL in .env.deploy, the tunnel URL is also stored in Upstash
# (key hs:backend-url) so the Vercel site forwards /api to this laptop; with HS_PUBLIC_URL set
# there too, the QR codes point at the Vercel address instead of the tunnel.
set -euo pipefail
cd "$(dirname "$0")"
LOG=.share.log
rm -f .share-url "$LOG"
[ -f .env.deploy ] && { set -a; . ./.env.deploy; set +a; }
# Upstash REST: same host and token as the rediss:// URL
upstash() {
  [ -n "${HS_REDIS_URL:-}" ] || return 0
  local rest token
  rest="https://$(python3 -c 'import os,urllib.parse as u;print(u.urlparse(os.environ["HS_REDIS_URL"]).hostname)')"
  token="$(python3 -c 'import os,urllib.parse as u;print(u.urlparse(os.environ["HS_REDIS_URL"]).password)')"
  if [ $# -gt 1 ]; then   # value in the body: a URL in the path would be split at its slashes
    curl -sf -X POST -H "Authorization: Bearer $token" --data-binary "$2" "$rest/$1" | grep -q '"OK"'
  else
    curl -sf -H "Authorization: Bearer $token" "$rest/$1" >/dev/null
  fi
}
cleanup() { kill ${WEB:-} ${TUN:-} 2>/dev/null || true; rm -f .share-url; upstash "del/hs:backend-url" || true; }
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
# wait until the tunnel answers from outside (a new quick tunnel takes a few seconds to resolve)
for _ in $(seq 1 30); do curl -sf "$URL/api/health" >/dev/null && break; sleep 2; done
echo "${HS_PUBLIC_URL:-$URL}" > .share-url
if upstash "set/hs:backend-url" "$URL"; then
  [ -n "${HS_REDIS_URL:-}" ] && echo "  Hosted site now forwards to this laptop${HS_PUBLIC_URL:+: $HS_PUBLIC_URL}"
else
  echo "  Could not store the tunnel URL in Upstash: the hosted site will show the backend as offline."
fi
echo
echo "  Tunnel: $URL"
echo "  The QR codes in the app now point to ${HS_PUBLIC_URL:-the tunnel}. Ctrl-C to stop sharing."
wait $TUN
