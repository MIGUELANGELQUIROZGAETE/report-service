"""Tablas del servicio. El esquema real lo crea Alembic (migrations/)."""

import datetime as dt
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, Integer, Numeric, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    pass


class ProcessedEvent(Base):
    """Eventos ya consumidos: garantiza el consumo idempotente por eventId."""

    __tablename__ = "processed_event"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    processed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OrderFact(Base):
    """Una fila por orden creada, con el nombre del producto ya enriquecido."""

    __tablename__ = "order_fact"

    order_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    product_id: Mapped[int] = mapped_column(BigInteger)
    product_name: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    occurred_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class DailyReport(Base):
    """Resumen diario que calcula report-cron a partir de order-api."""

    __tablename__ = "daily_report"

    report_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    orders: Mapped[int] = mapped_column(Integer)
    units: Mapped[int] = mapped_column(Integer)
    revenue: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
