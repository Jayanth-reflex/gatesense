from datetime import time

from sqlalchemy import BigInteger, Boolean, Double, ForeignKey, Index, Text, Time
from sqlalchemy.orm import Mapped, mapped_column

from gatesense.db import Base


class Station(Base):
    __tablename__ = "stations"

    code: Mapped[str] = mapped_column(Text, primary_key=True)  # 'BMO'
    name: Mapped[str] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Double)
    lon: Mapped[float | None] = mapped_column(Double)
    zone: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(Text, default="Asia/Kolkata", server_default="Asia/Kolkata")


class Train(Base):
    __tablename__ = "trains"

    number: Mapped[str] = mapped_column(Text, primary_key=True)  # '47234'
    name: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str | None] = mapped_column(Text)  # MMTS/EXP/DEMU/FREIGHT/MAINT
    is_scheduled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (
        Index("ix_schedules_station_train", "station_code", "train_number", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    train_number: Mapped[str] = mapped_column(Text, ForeignKey("trains.number"))
    station_code: Mapped[str] = mapped_column(Text, ForeignKey("stations.code"))
    arr: Mapped[time | None] = mapped_column(Time)
    dep: Mapped[time | None] = mapped_column(Time)
    day_offset: Mapped[int] = mapped_column(default=0, server_default="0")
    distance_km: Mapped[float | None] = mapped_column(Double)
    halts: Mapped[bool | None] = mapped_column(Boolean)
    days_of_week: Mapped[str] = mapped_column(Text, default="DAILY", server_default="DAILY")
