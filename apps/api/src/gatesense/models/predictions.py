from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Index,
    Integer,
    Float,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from gatesense.db import Base


class ClosurePrediction(Base):
    __tablename__ = "closure_predictions"
    __table_args__ = (Index("ix_closure_predictions_gate_close", "gate_id", "predicted_close"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gate_id: Mapped[str] = mapped_column(Text)
    train_number: Mapped[str | None] = mapped_column(Text)
    predicted_close: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    predicted_open: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    p50_duration_s: Mapped[int | None] = mapped_column(Integer)
    p90_duration_s: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float | None] = mapped_column(Float)
    model_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ClosureStat(Base):
    """Pattern-mining output: P50/P90 closure durations per bucket."""

    __tablename__ = "closure_stats"
    __table_args__ = (
        Index("ix_closure_stats_bucket", "gate_id", "train_type", "hour", "dow", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gate_id: Mapped[str] = mapped_column(Text)
    train_type: Mapped[str] = mapped_column(Text)  # MMTS/EXP/FREIGHT/ALL
    hour: Mapped[int] = mapped_column(Integer)  # 0-23
    dow: Mapped[int] = mapped_column(Integer)  # 0=Mon .. 6=Sun, 7=ALL
    p50_duration_s: Mapped[int] = mapped_column(Integer)
    p90_duration_s: Mapped[int] = mapped_column(Integer)
    closures_per_hour: Mapped[float | None] = mapped_column(Float)
    sample_n: Mapped[int] = mapped_column(Integer, default=0)
    computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UnscheduledSlot(Base):
    """Recurring freight/maintenance closure slots learned from sensor events
    that match no scheduled passenger train."""

    __tablename__ = "unscheduled_slots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    gate_id: Mapped[str] = mapped_column(Text)
    start_min: Mapped[int] = mapped_column(Integer)  # minutes since midnight IST
    end_min: Mapped[int] = mapped_column(Integer)
    dow_mask: Mapped[int] = mapped_column(Integer, default=127)  # bit 0=Mon .. bit 6=Sun
    frequency: Mapped[float | None] = mapped_column(Float)  # observations per applicable day
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    label: Mapped[str | None] = mapped_column(Text)  # e.g. 'unscheduled train ~02:40-03:10'
