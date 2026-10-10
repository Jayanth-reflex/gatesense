from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class GateEventIn(BaseModel):
    """Sensor payload — shared contract for the HTTPS webhook AND the MQTT
    `gatesense/{station}/{gate_id}/event` topic. Firmware and phone-CV both
    emit exactly this shape."""

    device_id: str
    gate_id: str
    event: Literal["DOWN", "UP", "TRAIN_PASS"]
    ts: datetime
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    battery_pct: int | None = Field(default=None, ge=0, le=100)


class SensorHeartbeat(BaseModel):
    """Retained MQTT `gatesense/{station}/{gate_id}/status` payload."""

    device_id: str
    gate_id: str
    ts: datetime
    battery_pct: int | None = None
    fw_version: str | None = None
