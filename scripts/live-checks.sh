#!/usr/bin/env bash
# Integration checks against a real Postgres: sensor auth, crowd confirmation
# rules, notification delivery + dedup, quiet hours, MQTT ingest auth.
#
# Everything runs in a scratch database (<your database>_check) on the same
# server, recreated on each run, so dev data is never touched. Web push is sent
# for real (VAPID-signed, encrypted) to a local stand-in for the browser push
# service. Run from the repo root: ./scripts/live-checks.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/apps/api"

API_PORT=8011
PUSH_PORT=9911
WORK="$(mktemp -d)"
PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do [ -n "$pid" ] && kill "$pid" 2>/dev/null || true; done
  rm -rf "$WORK"
}
trap cleanup EXIT

BASE_URL="$(uv run python -c 'from gatesense.config import get_settings; print(get_settings().database_url)')"
export DATABASE_URL="${BASE_URL}_check"

echo "[1/4] scratch database ${DATABASE_URL##*/}"
BASE_URL="$BASE_URL" uv run python - <<'PY'
import asyncio, os
import asyncpg

async def main():
    base = os.environ["BASE_URL"].replace("+asyncpg", "")
    name = base.rsplit("/", 1)[1] + "_check"
    conn = await asyncpg.connect(base)
    await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await conn.execute(f'CREATE DATABASE "{name}"')
    await conn.close()

asyncio.run(main())
PY
uv run alembic upgrade head >/dev/null 2>&1
uv run python -m gatesense.ingest.seed --source samples >/dev/null

# Generate a VAPID key for this run if the environment has none.
if [ -z "$(uv run python -c 'from gatesense.config import get_settings as g; print(g().vapid_private_key or "")')" ]; then
  eval "$(uv run python -m gatesense.scripts.gen_vapid | grep -E '^VAPID_(PUBLIC|PRIVATE)_KEY=' | sed 's/^/export /')"
fi

echo "[2/4] start push stand-in (:$PUSH_PORT) and API (:$API_PORT)"
: > "$WORK/push.log"
uv run python tests/live/fake_push.py "$WORK/push.log" "$PUSH_PORT" 2>"$WORK/push.err" &
PUSH_PID=$!
PIDS+=("$PUSH_PID")
sleep 1
kill -0 "$PUSH_PID" 2>/dev/null || { echo "push stand-in failed to start (is port $PUSH_PORT in use?)"; tail -1 "$WORK/push.err"; exit 1; }
SCHEDULER_ENABLED=false MQTT_ENABLED=false MQTT_ALLOW_UNREGISTERED=false \
RATE_LIMIT_PER_DEVICE_S=1 CROWD_REQUIRE_DISTINCT_IPS=true TRUSTED_PROXY_HOPS=1 \
  uv run uvicorn gatesense.main:app --port "$API_PORT" >"$WORK/api.log" 2>&1 &
PIDS+=($!)
for _ in $(seq 1 30); do
  curl -sf "localhost:$API_PORT/healthz" >/dev/null 2>&1 && break
  sleep 1
done
curl -sf "localhost:$API_PORT/healthz" >/dev/null || { echo "API did not start:"; cat "$WORK/api.log"; exit 1; }

export GATESENSE_CHECK_API="http://localhost:$API_PORT" GATESENSE_CHECK_PUSH="http://127.0.0.1:$PUSH_PORT"
export MQTT_ALLOW_UNREGISTERED=false CROWD_REQUIRE_DISTINCT_IPS=true

echo "[3/4] API, crowd and notification checks"
uv run python tests/live/check_api.py "$WORK/push.log"

echo "[4/4] MQTT ingest authentication checks"
uv run python tests/live/check_mqtt_ingest.py 2>&1 | grep -v "^WARNING\|dropping event\|AUTO-REGISTERED"

if grep -qi "traceback" "$WORK/api.log"; then echo "API logged a traceback:"; grep -i -A8 traceback "$WORK/api.log"; exit 1; fi
echo
echo "PASS — live checks complete."
