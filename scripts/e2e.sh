#!/usr/bin/env bash
# End-to-end smoke test: brings up infra, runs the full pipeline, and asserts the
# API answers correctly — including a live sensor override flipping the gate state.
# Mirrors the hand-verified flow. Run from the repo root: ./scripts/e2e.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORT=8010
API_PID=""

cleanup() {
  [ -n "$API_PID" ] && kill "$API_PID" 2>/dev/null || true
}
trap cleanup EXIT

pass() { echo "  ✓ $1"; }
fail() { echo "  ✗ $1"; exit 1; }

db_reachable() { (exec 3<>/dev/tcp/127.0.0.1/5432) 2>/dev/null; }

echo "[1/7] infra up"
if db_reachable; then
  # A Postgres is already listening (native install or a running stack): use it.
  pass "database already reachable on :5432"
else
  docker compose up -d db mosquitto >/dev/null
  for _ in $(seq 1 30); do
    docker compose exec -T db pg_isready -U gatesense >/dev/null 2>&1 && break
    sleep 2
  done
  db_reachable || fail "database did not come up"
fi

cd apps/api
export POLL_WINDOW_HOURS=24 SCHEDULER_ENABLED=false MQTT_ENABLED=false

echo "[2/7] migrate + seed"
uv run alembic upgrade head >/dev/null
uv run python -m gatesense.ingest.seed --source samples >/dev/null
pass "schema + sample data"

echo "[3/7] poll + predict"
uv run python -m gatesense.jobs.poller --once >/dev/null
uv run python -m gatesense.prediction.engine --once >/dev/null
pass "live positions + closure predictions"

echo "[4/7] ensure sim sensor device"
uv run python -c "
import asyncio
from gatesense.db import get_sessionmaker
from gatesense.sim.replay_day import ensure_sim_device
async def m():
    async with get_sessionmaker()() as s:
        print(await ensure_sim_device(s))
asyncio.run(m())
" >/dev/null
pass "sim device registered"

echo "[5/7] start API on :$PORT"
uv run uvicorn gatesense.main:app --port "$PORT" >/tmp/gatesense-e2e.log 2>&1 &
API_PID=$!
for _ in $(seq 1 30); do
  curl -sf "localhost:$PORT/healthz" >/dev/null 2>&1 && break
  sleep 1
done

echo "[6/7] assert endpoints"
curl -sf "localhost:$PORT/healthz" >/dev/null && pass "healthz" || fail "healthz"
curl -s "localhost:$PORT/api/v1/stations" | grep -q '"BMO"' && pass "stations has BMO" || fail "stations"
curl -s "localhost:$PORT/api/v1/gates/LC-250/status" | grep -q '"state"' && pass "status" || fail "status"
curl -s "localhost:$PORT/api/v1/gates/LC-250/closures?window=24h" | grep -q 'predicted_close' \
  && pass "closures" || fail "closures (none in 24h window?)"

echo "[7/7] sensor override"
NOW=$(python3 -c "from datetime import datetime,timezone;print(datetime.now(timezone.utc).isoformat())")
curl -s -X POST "localhost:$PORT/webhook/sensor" \
  -H "X-Device-Token: sim-token-lc250" -H "Content-Type: application/json" \
  -d "{\"device_id\":\"sim-esp32-lc250\",\"gate_id\":\"LC-250\",\"event\":\"DOWN\",\"ts\":\"$NOW\"}" \
  | grep -q '"ok":true' && pass "webhook accepted DOWN" || fail "webhook"
sleep 1
STATUS=$(curl -s "localhost:$PORT/api/v1/gates/LC-250/status")
echo "$STATUS" | grep -q '"source":"sensor"' && pass "status source=sensor" || fail "sensor override"
echo "$STATUS" | grep -q '"state":"CLOSED"' && pass "state=CLOSED" || fail "sensor override state"

echo
echo "PASS — GateSense end-to-end smoke complete."
