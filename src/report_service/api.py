"""report-api: consulta de reportes diarios y resumen general."""

import datetime as dt
import time
from collections.abc import Iterator
from decimal import Decimal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from report_service.config import Settings
from report_service.db import SessionFactory, is_db_up, make_engine, make_session_factory, migrate
from report_service.logs import bind_trace_id, configure_logging
from report_service.metrics import DAILY_REPORT_LAST_UPDATE, HTTP_DURATION, HTTP_REQUESTS
from report_service.models import DailyReport, OrderFact
from report_service.telemetry import setup_telemetry


class _Camel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class DailyReportOut(_Camel):
    date: dt.date
    orders: int
    units: int
    revenue: float
    updated_at: dt.datetime


class TopProduct(_Camel):
    product_id: int
    product_name: str
    units: int


class SummaryOut(_Camel):
    orders: int
    units: int
    revenue: float
    reported_days: int
    last_report_date: dt.date | None
    top_products: list[TopProduct]


def create_app(session_factory: SessionFactory) -> FastAPI:
    app = FastAPI(title="report-api", version="0.1.0")

    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    def last_update() -> float:
        try:
            with session_factory() as session:
                updated_at = session.scalar(select(func.max(DailyReport.updated_at)))
        except Exception:
            return float("nan")
        if updated_at is None:
            return 0.0
        return updated_at.replace(tzinfo=updated_at.tzinfo or dt.UTC).timestamp()

    DAILY_REPORT_LAST_UPDATE.set_function(last_update)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        bind_trace_id(request.headers.get("traceparent"))
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        path = route.path if route else "unmatched"
        HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - start)
        HTTP_REQUESTS.labels(request.method, path, response.status_code).inc()
        return response

    @app.get(
        "/api/reports/daily",
        response_model=DailyReportOut,
        responses={404: {"description": "Todavía no hay reporte para ese día"}},
    )
    def daily(date: dt.date, session: Session = Depends(get_session)):
        report = session.get(DailyReport, date)
        if report is None:
            raise HTTPException(status_code=404, detail=f"No hay reporte para {date}")
        return DailyReportOut(
            date=report.report_date,
            orders=report.orders,
            units=report.units,
            revenue=float(report.revenue),
            updated_at=report.updated_at,
        )

    @app.get("/api/reports/summary", response_model=SummaryOut)
    def summary(session: Session = Depends(get_session)):
        orders, units, revenue = session.execute(
            select(
                func.count(OrderFact.order_id),
                func.coalesce(func.sum(OrderFact.quantity), 0),
                func.coalesce(func.sum(OrderFact.total), Decimal(0)),
            )
        ).one()
        days, last_date = session.execute(
            select(func.count(DailyReport.report_date), func.max(DailyReport.report_date))
        ).one()
        units_sum = func.sum(OrderFact.quantity).label("units")
        top = session.execute(
            select(OrderFact.product_id, func.max(OrderFact.product_name), units_sum)
            .group_by(OrderFact.product_id)
            .order_by(desc(units_sum), OrderFact.product_id)
            .limit(5)
        ).all()
        return SummaryOut(
            orders=orders,
            units=units,
            revenue=float(revenue),
            reported_days=days,
            last_report_date=last_date,
            top_products=[TopProduct(product_id=p, product_name=n, units=u) for p, n, u in top],
        )

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "UP"}

    @app.get("/health/ready", include_in_schema=False)
    def ready():
        if is_db_up(session_factory):
            return {"status": "UP"}
        return JSONResponse({"status": "DOWN"}, status_code=503)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


def main() -> None:
    settings = Settings.from_env()
    configure_logging()
    engine = make_engine(settings)
    migrate(engine)
    app = create_app(make_session_factory(engine))
    setup_telemetry("report-api", app)
    uvicorn.run(app, host="0.0.0.0", port=settings.http_port, log_config=None)
