#!/usr/bin/env bash
# Rebuild the marico DB to its initial state: master data from the Excel,
# empty operational tables. Runs as the app user from .env (no sudo).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
export MYSQL_PWD="$DB_PASSWORD"
.venv/bin/python db/build_seed.py
mysql -h "$DB_HOST" -P "$DB_PORT" -u "$DB_USER" < db/seed.sql
mysql -h "$DB_HOST" -P "$DB_PORT" -u "$DB_USER" < db/ops_schema.sql
echo "marico DB reset."
