"""report-cron: job de una sola ejecución que consolida las órdenes de ayer en `daily_report`."""

import datetime as dt
from decimal import Decimal

import structlog
from opentelemetry import trace
from sqlalchemy import select

from report_service.clients import Order, OrderClient
from report_service.config import Settings
from report_service.db import SessionFactory, make_engine, make_session_factory, migrate
from report_service.logs import bind_trace_id, configure_logging
from report_service.models import DailyReport, OrderFact
from report_service.telemetry import setup_telemetry

log = structlog.get_logger()
tracer = trace.get_tracer("report-cron")


def aggregate(orders: list[Order]) -> tuple[int, int, Decimal]:
    """Devuelve (órdenes, unidades, ingresos) del conjunto de órdenes."""
    return (
        len(orders),
        sum(order.quantity for order in orders),
        sum((order.total for order in orders), Decimal(0)),
    )


def missing_in_facts(session_factory: SessionFactory, orders: list[Order]) -> list[int]:
    """Ids de órdenes que order-api tiene y `order_fact` (vía eventos) todavía no."""
    if not orders:
        return []
    ids = [order.id for order in orders]
    with session_factory() as session:
        known = set(session.scalars(select(OrderFact.order_id).where(OrderFact.order_id.in_(ids))))
    return sorted(set(ids) - known)


def run(
    session_factory: SessionFactory,
    orders_client: OrderClient,
    today: dt.date | None = None,
) -> DailyReport:
    """Calcula y guarda (upsert) el reporte de ayer. order-api es la fuente de verdad."""
    report_date = (today or dt.date.today()) - dt.timedelta(days=1)
    since = dt.datetime.combine(report_date, dt.time.min)
    # order-api solo filtra por `since`: se descartan las órdenes de hoy.
    orders = [o for o in orders_client.orders_since(since) if o.created_at.date() == report_date]
    count, units, revenue = aggregate(orders)

    missing = missing_in_facts(session_factory, orders)
    if missing:
        log.warning(
            "reconciliation_mismatch",
            report_date=str(report_date),
            missing=missing[:20],
            missing_count=len(missing),
        )

    with session_factory.begin() as session:
        report = session.get(DailyReport, report_date)
        if report is None:
            report = DailyReport(report_date=report_date)
            session.add(report)
        report.orders, report.units, report.revenue = count, units, revenue
        report.updated_at = dt.datetime.now(dt.UTC)
    log.info(
        "daily_report_ok",
        report_date=str(report_date),
        orders=count,
        units=units,
        revenue=str(revenue),
        updated_at=report.updated_at.isoformat(),
    )
    return report


def main() -> int:
    """Código de salida: 0 si el reporte se guardó, 1 si falló."""
    settings = Settings.from_env()
    configure_logging()
    setup_telemetry("report-cron")
    orders_client = OrderClient(settings.order_api_url, settings.http_timeout)
    try:
        with tracer.start_as_current_span("daily-report"):
            bind_trace_id()
            engine = make_engine(settings)
            migrate(engine)
            run(make_session_factory(engine), orders_client)
    except Exception:
        log.exception("daily_report_failed")
        return 1
    finally:
        orders_client.close()
    return 0
