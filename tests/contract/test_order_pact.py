"""Pact del consumidor report-cron hacia el proveedor order-api.

Genera `pacts/report-cron-order-api.json`. Solo se especifica lo que el cron usa.
"""

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("pact", reason="pact-python no está instalado para esta plataforma")
from pact import Pact, match  # noqa: E402

from report_service.clients import OrderClient  # noqa: E402

PACTS_DIR = Path(__file__).resolve().parents[2] / "pacts"
JSON = "application/json"
# LocalDateTime de Java: con o sin fracción de segundo
LOCAL_DATETIME = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$"


@pytest.fixture(scope="module")
def order_mock():
    pact = Pact("report-cron", "order-api").with_specification("V4")
    (
        pact.upon_receiving("una consulta de órdenes desde ayer")
        .given("existen órdenes desde 2026-11-18")
        .with_request("GET", "/api/orders")
        .with_query_parameter("since", "2026-11-18T00:00:00")
        .will_respond_with(200)
        .with_body(
            match.each_like(
                {
                    "id": match.int(1),
                    "productId": match.int(7),
                    "quantity": match.int(2),
                    "total": match.decimal(21.0),
                    "createdAt": match.regex("2026-11-18T10:00:00", regex=LOCAL_DATETIME),
                },
                min=1,
            ),
            content_type=JSON,
        )
    )
    (
        pact.upon_receiving("una consulta de órdenes sin resultados")
        .given("no existen órdenes desde 2026-11-30")
        .with_request("GET", "/api/orders")
        .with_query_parameter("since", "2026-11-30T00:00:00")
        .will_respond_with(200)
        .with_body([], content_type=JSON)
    )
    with pact.serve() as server:  # al salir verifica que se usaron todas las interacciones
        yield server
    pact.write_file(PACTS_DIR, overwrite=True)


def test_lista_las_ordenes_desde_una_fecha(order_mock):
    client = OrderClient(str(order_mock.url), timeout=3)

    orders = client.orders_since(dt.datetime(2026, 11, 18))

    assert len(orders) >= 1
    assert orders[0].quantity > 0
    assert orders[0].total > Decimal(0)
    assert orders[0].created_at.date() == dt.date(2026, 11, 18)


def test_sin_ordenes_devuelve_lista_vacia(order_mock):
    client = OrderClient(str(order_mock.url), timeout=3)

    assert client.orders_since(dt.datetime(2026, 11, 30)) == []
