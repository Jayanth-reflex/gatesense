from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Confidence = Literal["HIGH", "MEDIUM", "LOW"]
GateState = Literal["OPEN", "CLOSED", "UNKNOWN"]
StatusSource = Literal["sensor", "crowd", "prediction", "none"]


class StationOut(BaseModel):
    code: str
    name: str
    lat: float | None = None
    lon: float | None = None
    zone: str | None = None


class GateOut(BaseModel):
    gate_id: str
    station_code: str
    name: str | None = None
    lat: float | None = None
    lon: float | None = None
    is_primary: bool = False


class GateStatusOut(BaseModel):
    gate_id: str
    state: GateState
    confidence: Confidence
    source: StatusSource
    last_confirmed_at: datetime | None = None
    sensor_online: bool = False
    detail: str | None = None  # human-readable, e.g. "closed for train 47234"
    next_closure: "ClosureWindowOut | None" = None
    as_of: datetime


class ClosureWindowOut(BaseModel):
    gate_id: str
    predicted_close: datetime
    predicted_open: datetime
    p90_open: datetime | None = None
    duration_s: int
    p90_duration_s: int | None = None
    train_numbers: list[str] = Field(default_factory=list)
    train_names: list[str] = Field(default_factory=list)
    confidence: Confidence
    merged_count: int = 1  # >1 => back-to-back trains merged into one closure


class PatternOut(BaseModel):
    gate_id: str
    hour: int
    dow: int
    closures_per_hour: float | None = None
    p50_duration_s: int
    p90_duration_s: int
    sample_n: int
    train_type: str = "ALL"


class UnscheduledSlotOut(BaseModel):
    gate_id: str
    start_min: int
    end_min: int
    dow_mask: int
    frequency: float | None = None
    label: str | None = None


class CrowdReportIn(BaseModel):
    device_id: str = Field(min_length=8, max_length=64)
    event: Literal["DOWN", "UP"] = "DOWN"


class CrowdReportOut(BaseModel):
    accepted: bool
    confirms_in_window: int
    threshold: int
    retry_after_s: int | None = None


class WebPushKeys(BaseModel):
    p256dh: str
    auth: str


class WebPushSubscription(BaseModel):
    endpoint: str
    keys: WebPushKeys


class SubscribeIn(BaseModel):
    channel: Literal["webpush", "telegram"]
    gate_id: str
    subscription: WebPushSubscription | None = None  # webpush
    telegram_chat_id: str | None = None  # telegram
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23)
    quiet_hours_end: int | None = Field(default=None, ge=0, le=24)


class SubscribeOut(BaseModel):
    id: int
    channel: str
    gate_id: str
