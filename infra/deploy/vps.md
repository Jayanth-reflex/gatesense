# Deploy on a small VPS (Hetzner / Contabo, ~€4/mo)

The most reliable and cheapest always-on option: one small VPS runs the whole
stack via Docker Compose, with Caddy terminating TLS. Also lets you self-host
Mosquitto if you outgrow HiveMQ's free 100-connection cap.

## Provision

```bash
# On a fresh Ubuntu 24.04 box:
curl -fsSL https://get.docker.com | sh
git clone <your-repo> gatesense && cd gatesense
cp .env.example .env      # then edit: real DATABASE_URL, VAPID, Telegram, MQTT creds
```

Point `DATABASE_URL` at either the bundled `db` service or an external Supabase
instance. For a fully self-contained box, keep the compose `db` service and set:

```
DATABASE_URL=postgresql+asyncpg://gatesense:gatesense@db:5432/gatesense
```

## Run

```bash
docker compose up -d --build            # db, mosquitto, api, web
docker compose exec api python -m gatesense.ingest.seed --source samples
```

## Caddy (TLS reverse proxy)

`/etc/caddy/Caddyfile`:

```
gatesense.example.com {
    reverse_proxy localhost:3000        # the PWA
}
api.gatesense.example.com {
    reverse_proxy localhost:8000        # the API
}
```

Caddy fetches and renews Let's Encrypt certs automatically. Set the web app's
`NEXT_PUBLIC_API_URL=https://api.gatesense.example.com` at build time.

Set `TRUSTED_PROXY_HOPS=1` in `.env`. Without it every request appears to come
from Caddy's own address, so the crowd-report rate limit and the distinct-IP
confirm rule treat all users as one. (Use `2` if Cloudflare's proxy sits in front
of Caddy.) Do not set it higher than the number of proxies you actually run — the
extra entries of `X-Forwarded-For` are written by the client.

## Keep it running

Compose restarts containers on reboot if you add `restart: unless-stopped` to each
service, or run the stack under a systemd unit:

```ini
# /etc/systemd/system/gatesense.service
[Unit]
Description=GateSense stack
Requires=docker.service
After=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/root/gatesense
ExecStart=/usr/bin/docker compose up -d
ExecStop=/usr/bin/docker compose down

[Install]
WantedBy=multi-user.target
```

## Self-hosted MQTT

The compose `mosquitto` service already runs a broker. For production, add a
password file (`mosquitto_passwd`) and set `allow_anonymous false` in
`infra/mosquitto/mosquitto.conf`, then point devices + the API at it with
`MQTT_USER`/`MQTT_PASSWORD`.
