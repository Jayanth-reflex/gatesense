"""Synthetic-day simulator (milestone M10).

Exercises the whole GateSense pipeline before any real hardware exists by
emitting the exact same ``GateEventIn`` stream a physical ESP32/phone sensor
would produce at the primary level crossing.

Run via ``python -m gatesense.sim.replay_day`` in one of three modes:

1. LIVE REPLAY (``--days N --speed X --transport http|mqtt [--inject-freight]``)
   Generates each scheduled train's closure at the primary gate's station for
   the next N days starting today (IST), then streams DOWN / TRAIN_PASS / UP
   events in real time (scaled by ``--speed``; 60 = one real second per
   simulated minute) either as HTTPS POSTs to ``/webhook/sensor`` or as JSON
   published to the MQTT ``{prefix}/{station}/{gate}/event`` topic. Only events
   still ahead of the current IST wall-clock are replayed, so a demo starts
   "now". ``--inject-freight`` adds 4-6 unscheduled (freight/maintenance)
   closures per day — the movements that are invisible in every public API.

2. INSTANT BACKFILL (``--days N --backfill [--inject-freight]``)
   Generates the same closures for the N days ENDING yesterday and writes
   ``gate_events`` rows (``source='sim'``) straight to the DB in bulk. This
   seeds history for the pattern-mining job. Prints the number written.

3. INJECT CLOSURE (``--inject-closure``)
   Sends one synthetic "gate closing in 2 minutes" alert for the primary gate
   through the real notification dispatcher, to exercise web push / Telegram
   delivery and dedup during a demo. Nothing is written to the predictions
   table; a second run inside the same 5-minute bucket delivers nothing.

Generation is fully seeded (``--seed``, default 42): identical for a given
seed and calendar date. The ONLY wall-clock dependency is the choice of which
dates count as "today"/"yesterday". All timestamps are timezone-aware and
stored in UTC; local wall-clock is ``settings.timezone`` (Asia/Kolkata).
"""
