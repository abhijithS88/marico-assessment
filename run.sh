#!/usr/bin/env bash
# Start the agent backend + public tunnel. Ctrl+C stops both.
# MySQL must already be running:  sudo systemctl start mysql
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a

if ! MYSQL_PWD="$DB_PASSWORD" mysql -u "$DB_USER" -e "SELECT 1" "$DB_NAME" >/dev/null 2>&1; then
  echo "MySQL is not reachable. Run: sudo systemctl start mysql"; exit 1
fi

.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
API=$!
bin/ngrok http 8000 --url="https://$NGROK_DOMAIN" --authtoken="$NGROK_AUTHTOKEN" --log=stdout --log-format=logfmt > ngrok.log 2>&1 &
TUNNEL=$!
trap 'kill $API $TUNNEL 2>/dev/null' EXIT

for i in $(seq 1 20); do
  curl -sf -o /dev/null "https://$NGROK_DOMAIN/health" && break; sleep 1
done
echo
echo "Backend (tools for Sarvam): https://$NGROK_DOMAIN"
echo "Demo console:               http://localhost:8000"
curl -s "https://$NGROK_DOMAIN/health" && echo "  <- public health OK" || echo "Tunnel not up yet; check ngrok.log"
wait
