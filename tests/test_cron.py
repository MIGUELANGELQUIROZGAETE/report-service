"""Cron: matemática del reporte, upsert, conciliación y código de salida."""

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from report_service import cron
from report_service.clients import Order
from report_service.models import DailyReport, OrderFact

HOY = dt.date(2026, 11, 19)
AYER = dt.date(2026, 11, 18)


def order(id, quantity, total, created_at="2026-11-18T10:00:00") -> Order:
    return Order(id=id, productId=7, quantity=quantity, total=total, createdAt=created_at)


class FakeOrders:
    def __init__(self, orders):
        self.orders = orders
        self.since = None

    def orders_since(self, since):
        self.since = since
        return self.orders

    def close(self):
        pass


def test_aggregate_suma_ordenes_unidades_e_ingresos():
    orders = [order(1, 2, "21.00"), order(2, 1, "0.10"), order(3, 4, "0.20")]

    assert cron.aggregate(orders) == (3, 7, Decimal("21.30"))  # sin errores de float


def test_aggregate_sin_ordenes():
    assert cron.aggregate([]) == (0, 0, Decimal(0))


def test_reporta_ayer_y_descarta_ordenes_de_hoy(session_factory):
    client = FakeOrders(
        [order(1, 2, "21"), order(2, 3, "30"), order(3, 9, "99", "2026-11-19T01:00:00")]
    )

    report = cron.run(session_factory, client, today=HOY)

    assert client.since == dt.datetime(2026, 11, 18, 0, 0)
    assert (report.report_date, report.orders, report.units, report.revenue) == (
        AYER,
        2,
        5,
        Decimal("51"),
    )


def test_upsert_es_idempotente_y_actualiza_el_dia(session_factory):
    cron.run(session_factory, FakeOrders([order(1, 1, "10")]), today=HOY)
    cron.run(session_factory, FakeOrders([order(1, 1, "10"), order(2, 2, "20")]), today=HOY)

    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(DailyReport)) == 1
        report = session.get(DailyReport, AYER)
    assert (report.orders, report.units, float(report.revenue)) == (2, 3, 30.0)


def test_dia_sin_ordenes_guarda_ceros(session_factory):
    report = cron.run(session_factory, FakeOrders([]), today=HOY)

    assert (report.orders, report.units, report.revenue) == (0, 0, Decimal(0))


def test_conciliacion_detecta_ordenes_que_faltan_en_order_fact(session_factory):
    with session_factory.begin() as session:
        session.add(
            OrderFact(
                order_id=1,
                event_id="e1",
                product_id=7,
                product_name="x",
                quantity=1,
                unit_price=Decimal(10),
                total=Decimal(10),
                occurred_at=dt.datetime(2026, 11, 18, 10, tzinfo=dt.UTC),
            )
        )

    assert cron.missing_in_facts(session_factory, [order(1, 1, "10"), order(2, 1, "10")]) == [2]
    assert cron.missing_in_facts(session_factory, []) == []


def test_main_devuelve_0_si_todo_sale_bien(monkeypatch, session_factory):
    monkeypatch.setattr(cron, "make_engine", lambda settings: None)
    monkeypatch.setattr(cron, "migrate", lambda engine: None)
    monkeypatch.setattr(cron, "make_session_factory", lambda engine: session_factory)
    monkeypatch.setattr(cron, "OrderClient", lambda *args: FakeOrders([order(1, 1, "10")]))

    assert cron.main() == 0


def test_main_devuelve_1_si_order_api_falla(monkeypatch, session_factory):
    class Roto(FakeOrders):
        def orders_since(self, since):
            raise RuntimeError("order-api caído")

    monkeypatch.setattr(cron, "make_engine", lambda settings: None)
    monkeypatch.setattr(cron, "migrate", lambda engine: None)
    monkeypatch.setattr(cron, "make_session_factory", lambda engine: session_factory)
    monkeypatch.setattr(cron, "OrderClient", lambda *args: Roto([]))

    assert cron.main() == 1
