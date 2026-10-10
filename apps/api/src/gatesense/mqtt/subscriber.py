"""MQTT sensor ingestion.

An ESP32 (or phone-CV rig) publishes gate events to
``{prefix}/{station}/{gate_id}/event`` (a :class:`GateEventIn` JSON, optionally
carrying the device's ``token``) and a retained heartbeat to
``.../status`` (a :class:`SensorHeartbeat` JSON).

paho-mqtt runs its network loop on a background thread; that thread only hands
messages to the asyncio side via ``loop.call_soon_threadsafe`` onto an
``asyncio.Queue``. A single consumer task drains the queue so every DB write
happens on the event loop. A broker outage never crashes the app: connection is
async with an auto-reconnect backoff, and every message is processed inside a
guard.
"""

import asyncio
import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime

import paho.mqtt.client as mqtt

from gatesense.config import Settings, get_settings
from gatesense.models import SensorDevice
from gatesense.schemas import GateEventIn
from gatesense.schemas.sensor import SensorHeartbeat
from gatesense.services.events import device_may_report, handle_gate_event

logger = logging.getLogger(__name__)


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    # Sensors should send tz-aware ISO timestamps; coerce naive to UTC so
    # downstream comparisons (watchdog staleness) never mix aware/naive.
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class MqttIngest:
    def __init__(self, session_factory, settings: Settings | None = None) -> None:
        self._session_factory = session_factory
        self._settings = settings or get_settings()
        self._client: mqtt.Client | None = None
        self._queue: asyncio.Queue[tuple[str, bytes]] | None = None
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if not self._settings.mqtt_enabled:
            logger.info("mqtt disabled (mqtt_enabled=false); subscriber not started")
            return
        self._loop = loop
        self._queue = asyncio.Queue()
        self._task = loop.create_task(self._consume())

        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
        if self._settings.mqtt_user:
            client.username_pw_set(self._settings.mqtt_user, self._settings.mqtt_password)
        # Managed brokers (e.g. HiveMQ Cloud) use TLS on 8883 with public CAs.
        if self._settings.mqtt_port == 8883:
            client.tls_set()
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client

        try:
            client.connect_async(self._settings.mqtt_host, self._settings.mqtt_port, keepalive=60)
            client.loop_start()
            logger.info(
                "mqtt subscriber starting (broker=%s:%s prefix=%s)",
                self._settings.mqtt_host,
                self._settings.mqtt_port,
                self._settings.mqtt_topic_prefix,
            )
        except Exception:  # noqa: BLE001 - never let broker issues crash startup
            logger.exception("mqtt connect_async failed; will not receive sensor events")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._client is not None:
            self._client.loop_stop()
            try:
                self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    # ------------------------------------------------------------------ paho thread
    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if getattr(reason_code, "is_failure", False):
            logger.error("mqtt connect refused: %s", reason_code)
            return
        prefix = self._settings.mqtt_topic_prefix
        client.subscribe([(f"{prefix}/+/+/event", 0), (f"{prefix}/+/+/status", 0)])
        logger.info("mqtt connected; subscribed to %s/+/+/{event,status}", prefix)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        # loop_start + reconnect_delay_set handle reconnection automatically.
        logger.warning("mqtt disconnected (rc=%s); auto-reconnecting", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        if self._loop is None or self._queue is None:
            return
        self._loop.call_soon_threadsafe(self._queue.put_nowait, (msg.topic, msg.payload))

    # ------------------------------------------------------------------ event loop
    async def _consume(self) -> None:
        assert self._queue is not None
        while True:
            topic, payload = await self._queue.get()
            try:
                await self._handle(topic, payload)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad message must not kill the loop
                logger.exception("mqtt message handling failed (topic=%s)", topic)
            finally:
                self._queue.task_done()

    async def _handle(self, topic: str, payload: bytes) -> None:
        if topic.endswith("/event"):
            await self._handle_event(payload)
        elif topic.endswith("/status"):
            await self._handle_status(payload)

    async def _handle_event(self, payload: bytes) -> None:
        data = json.loads(payload)
        token = data.pop("token", None) if isinstance(data, dict) else None
        kind_hint = data.get("kind") if isinstance(data, dict) else None
        ev = GateEventIn.model_validate(data)

        async with self._session_factory() as session:
            device = await session.get(SensorDevice, ev.device_id)
            if device is not None and device.token_hash:
                if token is None or not hmac.compare_digest(_sha256(token), device.token_hash):
                    logger.warning(
                        "dropping event: bad/missing token (device=%s gate=%s)",
                        ev.device_id,
                        ev.gate_id,
                    )
                    return
            elif not self._settings.mqtt_allow_unregistered:
                # Same bar as the HTTPS webhook: no minted token, no ingestion.
                logger.warning(
                    "dropping event: device=%s has no minted token "
                    "(run scripts.mint_device_token, or set MQTT_ALLOW_UNREGISTERED=true in dev)",
                    ev.device_id,
                )
                return
            elif device is None:
                device = SensorDevice(
                    id=ev.device_id,
                    gate_id=ev.gate_id,
                    station_code=self._settings.station_code,
                    kind=kind_hint or "esp32",
                    last_seen=datetime.now(UTC),
                )
                session.add(device)
                logger.warning(
                    "AUTO-REGISTERED unauthenticated sensor device=%s gate=%s kind=%s",
                    ev.device_id,
                    ev.gate_id,
                    device.kind,
                )

            if not device_may_report(device, ev.gate_id):
                logger.warning(
                    "dropping event: device=%s is registered for gate=%s, not %s",
                    ev.device_id,
                    device.gate_id,
                    ev.gate_id,
                )
                return

            # handle_gate_event persists the event, updates device.last_seen and
            # commits the transaction.
            await handle_gate_event(session, ev, device=device)

    async def _handle_status(self, payload: bytes) -> None:
        hb = SensorHeartbeat.model_validate(json.loads(payload))
        async with self._session_factory() as session:
            device = await session.get(SensorDevice, hb.device_id)
            if device is None:
                if not self._settings.mqtt_allow_unregistered:
                    return  # heartbeats never create devices outside dev mode
                device = SensorDevice(
                    id=hb.device_id,
                    gate_id=hb.gate_id,
                    station_code=self._settings.station_code,
                    kind="esp32",
                )
                session.add(device)
            device.last_seen = _aware(hb.ts)
            if hb.battery_pct is not None:
                device.battery_pct = hb.battery_pct
            if hb.fw_version is not None:
                device.fw_version = hb.fw_version
            if hb.gate_id and not device.gate_id:
                device.gate_id = hb.gate_id
            await session.commit()


def create(session_factory) -> MqttIngest:
    """Factory for the integrator: build with the app's async_sessionmaker."""
    return MqttIngest(session_factory)
