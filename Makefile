# GateSense dev entrypoints. Backend commands run from apps/api via uv.
API=cd apps/api && uv run
COMPOSE=docker compose

.PHONY: up down bootstrap migrate seed poll-once predict-once mine sim-day sim-closure \
        gen-vapid mint-token test e2e live-checks web-dev api-dev

up:            ## start db + mosquitto (infra only)
	$(COMPOSE) up -d db mosquitto

up-all:        ## start full stack (db, mosquitto, api, web)
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

migrate:
	$(API) alembic upgrade head

seed:          ## idempotent seed from committed sample dataset
	$(API) python -m gatesense.ingest.seed --source samples

seed-raw:      ## seed from a real data.gov.in download in data/raw/
	$(API) python -m gatesense.ingest.seed --source $(FILE)

poll-once:
	$(API) python -m gatesense.jobs.poller --once

predict-once:
	$(API) python -m gatesense.prediction.engine --once

mine:
	$(API) python -m gatesense.jobs.pattern_mining --once

sim-day:       ## replay one synthetic day of gate events (accelerated)
	$(API) python -m gatesense.sim.replay_day --days 1 --speed 60 --transport http

sim-month:     ## backfill 30 synthetic days directly into the DB (instant)
	$(API) python -m gatesense.sim.replay_day --days 30 --backfill --inject-freight

sim-closure:   ## send one synthetic "closing soon" alert through the dispatcher
	$(API) python -m gatesense.sim.replay_day --inject-closure

gen-vapid:
	$(API) python -m gatesense.scripts.gen_vapid

mint-token:    ## mint a sensor device token: make mint-token DEVICE=esp32-lc250-01
	$(API) python -m gatesense.scripts.mint_device_token --device-id $(DEVICE) --gate-id LC-250

api-dev:
	$(API) uvicorn gatesense.main:app --reload --port 8000

web-dev:
	cd apps/web && npm run dev

test:
	cd apps/api && uv run pytest -q
	cd apps/web && npm test --silent

e2e:
	./scripts/e2e.sh

live-checks:   ## integration checks against Postgres, in a scratch database
	./scripts/live-checks.sh

bootstrap: up migrate seed poll-once predict-once   ## fresh-clone to working API
	@echo "Bootstrap complete. Run 'make api-dev' and 'make web-dev'."
