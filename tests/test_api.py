"""API: endpoints de reportes, salud y métricas (TestClient + SQLite)."""

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from report_service.api import create_app
from report_service.models import DailyReport, OrderFact


@pytest.fixture
def client(session_factory):
    return TestClient(create_app(session_factory))


def add_fact(session, order_id, product_id, name, quantity, total):
    session.add(
        OrderFact(
            order_id=order_id,
            event_id=f"e{order_id}",
            product_id=product_id,
            product_name=name,
            quantity=quantity,
            unit_price=Decimal(total) / quantity,
            total=Decimal(total),
            occurred_at=dt.datetime(2026, 11, 18, 10, tzinfo=dt.UTC),
        )
    )


def test_daily_devuelve_el_reporte(client, session_factory):
    with session_factory.begin() as session:
        session.add(
            DailyReport(
                report_date=dt.date(2026, 11, 18),
                orders=3,
                units=7,
                revenue=Decimal("63.50"),
                updated_at=dt.datetime(2026, 11, 19, 2, 0, tzinfo=dt.UTC),
            )
        )

    response = client.get("/api/reports/daily", params={"date": "2026-11-18"})

    assert response.status_code == 200
    body = response.json()
    assert (body["date"], body["orders"], body["units"], body["revenue"]) == (
        "2026-11-18",
        3,
        7,
        63.5,
    )
    assert body["updatedAt"].startswith("2026-11-19T02:00:00")


def test_daily_sin_reporte_es_404(client):
    response = client.get("/api/reports/daily", params={"date": "2026-01-01"})

    assert response.status_code == 404
    assert "2026-01-01" in response.json()["detail"]


@pytest.mark.parametrize("params", [{}, {"date": "ayer"}, {"date": "2026-13-45"}])
def test_daily_con_fecha_invalida_es_422(client, params):
    assert client.get("/api/reports/daily", params=params).status_code == 422


def test_summary_vacio(client):
    response = client.get("/api/reports/summary")

    assert response.status_code == 200
    assert response.json() == {
        "orders": 0,
        "units": 0,
        "revenue": 0.0,
        "reportedDays": 0,
        "lastReportDate": None,
        "topProducts": [],
    }


def test_summary_con_datos_y_top_de_productos(client, session_factory):
    with session_factory.begin() as session:
        add_fact(session, 1, 7, "Teclado", 2, "20")
        add_fact(session, 2, 7, "Teclado", 3, "30")
        add_fact(session, 3, 8, "Mouse", 1, "5.5")
        session.add(
            DailyReport(report_date=dt.date(2026, 11, 17), orders=1, units=1, revenue=Decimal(1))
        )
        session.add(
            DailyReport(report_date=dt.date(2026, 11, 18), orders=2, units=3, revenue=Decimal(2))
        )

    body = client.get("/api/reports/summary").json()

    assert (body["orders"], body["units"], body["revenue"]) == (3, 6, 55.5)
    assert (body["reportedDays"], body["lastReportDate"]) == (2, "2026-11-18")
    assert body["topProducts"] == [
        {"productId": 7, "productName": "Teclado", "units": 5},
        {"productId": 8, "productName": "Mouse", "units": 1},
    ]


def test_salud_live_y_ready(client):
    assert client.get("/health/live").json() == {"status": "UP"}
    assert client.get("/health/ready").json() == {"status": "UP"}


def test_ready_es_503_si_la_bd_no_responde():
    def sin_bd():
        raise ConnectionError("BD caída")

    response = TestClient(create_app(sin_bd)).get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "DOWN"}


def test_metrics_expone_peticiones_y_ultima_actualizacion(client):
    client.get("/api/reports/summary")

    text = client.get("/metrics").text

    assert (
        'report_http_requests_total{method="GET",path="/api/reports/summary",status="200"}' in text
    )
    assert "report_daily_last_update_timestamp_seconds" in text


def test_openapi_generado_coincide_con_contracts(client):
    contrato_yaml = Path(__file__).resolve().parents[1] / "contracts" / "openapi.yaml"
    spec = yaml.safe_load(contrato_yaml.read_text(encoding="utf-8"))
    contrato = {(path, method) for path, item in spec["paths"].items() for method in item}
    generado = {
        (path, method)
        for path, item in client.get("/openapi.json").json()["paths"].items()
        for method in item
    }

    assert generado == contrato
