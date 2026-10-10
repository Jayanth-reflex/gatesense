# Deploy the API to Fly.io

The GateSense API must run **always-on**: APScheduler drives the live-status
poller, notifier, watchdog and nightly pattern-mining in-process. Do **not** use a
scale-to-zero / serverless target — a sleeping machine stops polling.

## `fly.toml`

```toml
app = "gatesense-api"
primary_region = "bom"   # Mumbai, closest to Hyderabad

[build]
  dockerfile = "apps/api/Dockerfile"

[deploy]
  release_command = "alembic upgrade head"

[env]
  LIVE_STATUS_PROVIDER = "mock"   # switch to "rapidapi" once you have a key
  SCHEDULER_ENABLED = "true"
  MQTT_ENABLED = "true"

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = false      # keep it running
  auto_start_machines = true
  min_machines_running = 1

  [[http_service.checks]]
    path = "/healthz"
    interval = "15s"
    timeout = "3s"

[[vm]]
  size = "shared-cpu-1x"
  memory = "512mb"
```

## Steps

```bash
fly launch --no-deploy            # generate app, pick region bom
fly secrets set \
  DATABASE_URL="postgresql+asyncpg://...supabase..." \
  VAPID_PUBLIC_KEY=... VAPID_PRIVATE_KEY=... \
  TELEGRAM_BOT_TOKEN=... TELEGRAM_BOT_USERNAME=YourGateBot TELEGRAM_CHANNEL=@yourchannel \
  TRUSTED_PROXY_HOPS=1 \
  MQTT_HOST=...hivemq... MQTT_PORT=8883 MQTT_USER=... MQTT_PASSWORD=... \
  RAPIDAPI_KEY=... RAPIDAPI_HOST=...     # only if LIVE_STATUS_PROVIDER=rapidapi
fly deploy                        # builds apps/api/Dockerfile from repo root

# One-time seed (release_command already ran migrations):
fly ssh console -C "python -m gatesense.ingest.seed --source samples"
```

The Dockerfile's build context is the repo root, so `fly deploy` must run from the
repo root (Fly reads `build.dockerfile` relative to it).

## Cost

`shared-cpu-1x` / 256–512 MB sits within Fly's small allowance; a single always-on
machine is roughly free-to-a-few-dollars/month. This is the reliable choice for the
continuous poller (Render's free tier sleeps).
