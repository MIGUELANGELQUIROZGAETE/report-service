"""Worker: idempotencia, decisión de DLQ, reintentos y topología AMQP."""

import json
import threading
import uuid
from unittest.mock import MagicMock

import httpx
import pytest
from pika.exceptions import AMQPConnectionError
from sqlalchemy import func, select

from report_service import worker
from report_service.config import Settings
from report_service.metrics import EVENTS_DEAD_LETTERED, EVENTS_FAILED, EVENTS_PROCESSED
from report_service.models import OrderFact, ProcessedEvent
from report_service.worker import OrderCreated, Outcome, process_message, should_dead_letter


class FakeCatalog:
    def __init__(self, name="Teclado", fail_times=0):
        self.name = name
        self.fail_times = fail_times
        self.calls = 0

    def product_name(self, product_id):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise httpx.ConnectTimeout("catalog caído")
        return self.name


def message(event_id=None, order_id=1, **overrides) -> bytes:
    body = {
        "eventId": event_id or str(uuid.uuid4()),
        "occurredAt": "2026-11-19T10:00:00Z",
        "orderId": order_id,
        "productId": 7,
        "quantity": 2,
        "unitPrice": 10.5,
        "total": 21.0,
    } | overrides
    return json.dumps(body).encode()


def count(session_factory, model) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(model))


def counter(metric) -> float:
    return metric._value.get()


def process(body, session_factory, catalog, max_attempts=3):
    return process_message(body, session_factory, catalog, max_attempts, 0.5, sleep=lambda _: None)


def test_procesa_y_enriquece_el_nombre_del_producto(session_factory):
    antes = counter(EVENTS_PROCESSED)

    assert process(message(order_id=5), session_factory, FakeCatalog("Mouse")) is Outcome.ACK

    with session_factory() as session:
        fact = session.get(OrderFact, 5)
    assert (fact.product_name, fact.quantity, float(fact.total)) == ("Mouse", 2, 21.0)
    assert counter(EVENTS_PROCESSED) == antes + 1


def test_evento_duplicado_se_ignora_sin_llamar_al_catalogo(session_factory):
    event_id = str(uuid.uuid4())
    catalog = FakeCatalog()

    process(message(event_id), session_factory, catalog)
    resultado = process(message(event_id), session_factory, catalog)

    assert resultado is Outcome.ACK
    assert catalog.calls == 1
    assert count(session_factory, OrderFact) == 1
    assert count(session_factory, ProcessedEvent) == 1


def test_reintenta_y_se_recupera_antes_del_tercer_fallo(session_factory):
    catalog = FakeCatalog(fail_times=2)
    dead_antes = counter(EVENTS_DEAD_LETTERED)

    assert process(message(), session_factory, catalog) is Outcome.ACK

    assert catalog.calls == 3
    assert count(session_factory, OrderFact) == 1
    assert counter(EVENTS_DEAD_LETTERED) == dead_antes


def test_tres_fallos_van_a_la_dlq_y_no_guardan_nada(session_factory):
    catalog = FakeCatalog(fail_times=99)
    failed_antes = counter(EVENTS_FAILED)
    dead_antes = counter(EVENTS_DEAD_LETTERED)

    assert process(message(), session_factory, catalog) is Outcome.DEAD_LETTER

    assert catalog.calls == 3
    assert count(session_factory, OrderFact) == 0
    assert count(session_factory, ProcessedEvent) == 0
    assert counter(EVENTS_FAILED) == failed_antes + 3
    assert counter(EVENTS_DEAD_LETTERED) == dead_antes + 1


def test_mensaje_invalido_termina_en_la_dlq(session_factory):
    assert process(b"no es json", session_factory, FakeCatalog()) is Outcome.DEAD_LETTER


def test_espera_creciente_entre_reintentos(session_factory):
    esperas = []

    process_message(
        message(), session_factory, FakeCatalog(fail_times=99), 3, 0.5, sleep=esperas.append
    )

    assert esperas == [0.5, 1.0]  # no se espera después del último intento


@pytest.mark.parametrize(("attempt", "expected"), [(1, False), (2, False), (3, True), (4, True)])
def test_decision_de_dlq(attempt, expected):
    assert should_dead_letter(attempt, max_attempts=3) is expected


def test_topologia_sigue_las_convenciones():
    channel = MagicMock()

    worker.declare_topology(channel)

    channel.exchange_declare.assert_any_call("orders", exchange_type="topic", durable=True)
    channel.exchange_declare.assert_any_call("orders.dlx", exchange_type="fanout", durable=True)
    channel.queue_declare.assert_any_call("report.order-created.dlq", durable=True)
    channel.queue_declare.assert_any_call(
        "report.order-created", durable=True, arguments={"x-dead-letter-exchange": "orders.dlx"}
    )
    channel.queue_bind.assert_any_call("report.order-created.dlq", "orders.dlx")
    channel.queue_bind.assert_any_call(
        "report.order-created", "orders", routing_key="order.created"
    )


def test_on_delivery_ack_o_nack_sin_requeue(session_factory):
    settings = MagicMock(max_attempts=1, retry_backoff=0)
    method = MagicMock(delivery_tag=42)

    ok = MagicMock()
    worker.on_delivery(ok, method, message(), settings, session_factory, FakeCatalog())
    ok.basic_ack.assert_called_once_with(42)

    mal = MagicMock()
    worker.on_delivery(mal, method, message(), settings, session_factory, FakeCatalog(fail_times=9))
    mal.basic_nack.assert_called_once_with(42, requeue=False)


def test_modelo_acepta_el_contrato_del_mensaje():
    event = OrderCreated.model_validate_json(message(order_id=3))

    assert (event.order_id, event.product_id, float(event.unit_price)) == (3, 7, 10.5)


class FakeChannel:
    """Canal AMQP falso: entrega una espera vacía y luego los mensajes indicados."""

    def __init__(self, bodies, stop):
        self.bodies, self.stop = bodies, stop
        self.acked, self.nacked = [], []

    def exchange_declare(self, *args, **kwargs): ...
    def queue_declare(self, *args, **kwargs): ...
    def queue_bind(self, *args, **kwargs): ...
    def basic_qos(self, **kwargs): ...

    def consume(self, queue, inactivity_timeout):
        yield None, None, None  # inactividad: no hace nada
        for tag, body in enumerate(self.bodies, start=1):
            yield MagicMock(delivery_tag=tag), None, body
        self.stop.set()
        yield None, None, None  # el worker ve `stop` y termina

    def basic_ack(self, tag):
        self.acked.append(tag)

    def basic_nack(self, tag, requeue):
        self.nacked.append((tag, requeue))


class FakeConnection:
    def __init__(self, channel):
        self._channel = channel

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def channel(self):
        return self._channel


def test_consume_confirma_los_buenos_y_rechaza_sin_requeue_los_malos(monkeypatch, session_factory):
    stop, connected = threading.Event(), threading.Event()
    channel = FakeChannel([message(), b"basura"], stop)
    monkeypatch.setattr(worker.pika, "BlockingConnection", lambda params: FakeConnection(channel))
    settings = Settings(max_attempts=2, retry_backoff=0)

    worker.consume(settings, session_factory, FakeCatalog(), connected, stop)

    assert channel.acked == [1]
    assert channel.nacked == [(2, False)]
    assert not connected.is_set()  # al salir deja de estar "ready"


def test_run_reconecta_si_rabbitmq_no_esta_disponible(monkeypatch):
    stop = threading.Event()
    intentos = []

    def consume_caido(*args):
        intentos.append(1)
        raise AMQPConnectionError("broker caído")

    monkeypatch.setattr(worker, "consume", consume_caido)
    monkeypatch.setattr(stop, "wait", lambda segundos: stop.set())  # sin esperar 5 s reales

    worker.run(MagicMock(), None, None, threading.Event(), stop)

    assert len(intentos) == 1
