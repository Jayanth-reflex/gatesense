from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Text, func
from sqlalchemy.dialects.postgresql import INT4RANGE, Range
from sqlalchemy.orm import Mapped, mapped_column

from gatesense.db import Base


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(Text)  # 'webpush'|'telegram'
    endpoint: Mapped[str | None] = mapped_column(Text)  # webpush
    p256dh: Mapped[str | None] = mapped_column(Text)
    auth: Mapped[str | None] = mapped_column(Text)
    telegram_chat_id: Mapped[str | None] = mapped_column(Text)
    gate_id: Mapped[str | None] = mapped_column(Text)
    quiet_hours: Mapped[Range[int] | None] = mapped_column(INT4RANGE)  # local hours [start, end)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SentNotification(Base):
    """Dedupe ledger: one row per (closure_key, subscription)."""

    __tablename__ = "sent_notifications"
    __table_args__ = (
        Index("ix_sent_notifications_key_sub", "closure_key", "subscription_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    closure_key: Mapped[str] = mapped_column(Text)  # gate_id + rounded predicted_close
    subscription_id: Mapped[int] = mapped_column(BigInteger)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
