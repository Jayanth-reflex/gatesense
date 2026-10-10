from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Float,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from gatesense.db import Base


class Gate(Base):
    """Level-crossing registry — makes the system multi-station-ready."""

    __tablename__ = "gates"

    gate_id: Mapped[str] = mapped_column(Text, primary_key=True)  # 'LC-250'
    station_code: Mapped[str] = mapped_column(Text, ForeignKey("stations.code"))
    name: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Double)
    lon: Mapped[float | None] = mapped_column(Double)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class GateEvent(Base):
    """Ground truth from sensor/crowd. Closure = DOWN paired with next UP."""

    __tablename__ = "gate_events"
    __table_args__ = (Index("ix_gate_events_gate_ts", "gate_id", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    station_code: Mapped[str | None] = mapped_column(Text)
    gate_id: Mapped[str] = mapped_column(Text)
    event: Mapped[str] = mapped_column(Text)  # 'DOWN'|'UP'|'TRAIN_PASS'
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text)  # 'esp32'|'phone_cv'|'crowd'|'sim'
    confidence: Mapped[float] = mapped_column(Float, default=1.0)


class CrowdReport(Base):
    """Raw crowd inputs kept separately for anti-spam; confirmed reports also
    land in gate_events with source='crowd'."""

    __tablename__ = "crowd_reports"
    __table_args__ = (Index("ix_crowd_reports_gate_ts", "gate_id", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gate_id: Mapped[str] = mapped_column(Text)
    device_hash: Mapped[str] = mapped_column(Text)
    ip_hash: Mapped[str | None] = mapped_column(Text)
    event: Mapped[str] = mapped_column(Text)  # 'DOWN'|'UP'
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SensorDevice(Base):
    __tablename__ = "sensor_devices"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    gate_id: Mapped[str | None] = mapped_column(Text)
    station_code: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(Text)  # 'esp32'|'phone'
    token_hash: Mapped[str | None] = mapped_column(Text)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    battery_pct: Mapped[int | None] = mapped_column(Integer)
    fw_version: Mapped[str | None] = mapped_column(Text)


class GateTrainTiming(Base):
    """Per-(gate, train) run time from the previous station and learned gate lead."""

    __tablename__ = "gate_train_timing"

    gate_id: Mapped[str] = mapped_column(Text, primary_key=True)
    train_number: Mapped[str] = mapped_column(Text, primary_key=True)
    prev_station_code: Mapped[str | None] = mapped_column(Text)
    run_time_s: Mapped[int] = mapped_column(Integer, default=180)
    gate_lead_s: Mapped[int] = mapped_column(Integer, default=180)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
