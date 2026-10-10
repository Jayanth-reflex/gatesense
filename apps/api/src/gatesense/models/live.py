from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from gatesense.db import Base


class LivePosition(Base):
    __tablename__ = "live_positions"
    __table_args__ = (
        Index("ix_live_positions_train_observed", "train_number", "observed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    train_number: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_station: Mapped[str | None] = mapped_column(Text)
    delay_min: Mapped[int] = mapped_column(Integer, default=0)
    next_station: Mapped[str | None] = mapped_column(Text)
    eta_next: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text)  # 'rapidapi'|'scrape'|'crowd'|'mock'
