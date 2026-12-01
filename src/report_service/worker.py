"""report-worker: consume `order.created` de RabbitMQ y guarda un `order_fact` por orden."""

import datetime as dt
import signal
import threading
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from enum import StrEnum

import pika
import structlog
from opentelemetry import trace
from pika.exceptions import AMQPError
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import IntegrityError

from report_service.clients import CatalogClient
from report_service.config import Settings
from report_service.db import SessionFactory, is_db_up, make_engine, make_session_factory, migrate
from report_service.health import serve
from report_service.logs import bind_trace_id, configure_logging
from report_service.metrics import EVENTS_DEAD_LETTERED, EVENTS_FAILED, EVENTS_PROCESSED
from report_service.models import OrderFact, ProcessedEvent
from report_service.telemetry import setup_telemetry

EXCHANGE = "orders"
ROUTING_KEY = "order.created"
DLX = "orders.dlx"
QUEUE = "report.order-created"
DLQ = "report.order-created.dlq"

log = structlog.get_logger()
tracer = trace.get_tracer("report-worker")


class OrderCreated(BaseModel):
    """Mensaje `order.created` (contrato de mensajería de las convenciones)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    event_id: uuid.UUID
    occurred_at: dt.datetime
    order_id: int
    product_id: int
    quantity: int
    unit_price: Decimal
    total: Decimal


class Outcome(StrEnum):
    ACK = "ack"
    DEAD_LETTER = "dead_letter"


def should_dead_letter(attempt: int, max_attempts: int) -> bool:
    """Tras el último intento fallido el mensaje se rechaza sin requeue (va a la DLQ)."""
    return attempt >= max_attempts


def handle_event(
    event: OrderCreated, session_factory: SessionFactory, catalog: CatalogClient
) -> bool:
    """Guarda el hecho de la orden. Devuelve False si el evento ya estaba procesado."""
    event_id = str(event.event_id)
    with session_factory() as session:
        if session.get(ProcessedEvent, event_id):
            return False
    product_name = catalog.product_name(event.product_id)  # fuera de la transacción
    try:
        with session_factory.begin() as session:
            session.add(ProcessedEvent(event_id=event_id))
            session.add(
                OrderFact(
                    order_id=event.order_id,
                    event_id=event_id,
                    product_id=event.product_id,
                    product_name=product_name,
                    quantity=event.quantity,
                    unit_price=event.unit_price,
                    total=event.total,
                    occurred_at=event.occurred_at,
                )
            )
    except IntegrityError:
        return False  # otro consumidor ganó la carrera con el mismo evento
    return True


def process_message(
    body: bytes,
    session_factory: SessionFactory,
    catalog: CatalogClient,
    max_attempts: int,
    backoff: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Outcome:
    """Procesa un mensaje con reintentos acotados. DEAD_LETTER = rechazar sin requeue."""
    for attempt in range(1, max_attempts + 1):
        try:
            event = OrderCreated.model_validate_json(body)
            processed = handle_event(event, session_factory, catalog)
        except Exception as err:
            EVENTS_FAILED.inc()
            log.warning("event_failed", attempt=attempt, max_attempts=max_attempts, error=str(err))
            if should_dead_letter(attempt, max_attempts):
                EVENTS_DEAD_LETTERED.inc()
                log.error("event_dead_lettered", attempts=attempt)
                return Outcome.DEAD_LETTER
            sleep(backoff * attempt)
        else:
            if processed:
                EVENTS_PROCESSED.inc()
                log.info("event_processed", event_id=str(event.event_id), order_id=event.order_id)
            else:
                log.info("event_duplicate", event_id=str(event.event_id))
            return Outcome.ACK
    raise ValueError("max_attempts debe ser >= 1")


def declare_topology(channel) -> None:
    """Declara exchange, DLX, DLQ y la cola del consumidor (idempotente)."""
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(DLX, exchange_type="fanout", durable=True)
    channel.queue_declare(DLQ, durable=True)
    channel.queue_bind(DLQ, DLX)
    channel.queue_declare(QUEUE, durable=True, arguments={"x-dead-letter-exchange": DLX})
    channel.queue_bind(QUEUE, EXCHANGE, routing_key=ROUTING_KEY)


def on_delivery(channel, method, body: bytes, settings: Settings, session_factory, catalog) -> None:
    with tracer.start_as_current_span("process order.created"):
        bind_trace_id()
        outcome = process_message(
            body, session_factory, catalog, settings.max_attempts, settings.retry_backoff
        )
    if outcome is Outcome.ACK:
        channel.basic_ack(method.delivery_tag)
    else:
        channel.basic_nack(method.delivery_tag, requeue=False)


def consume(settings: Settings, session_factory, catalog, connected: threading.Event, stop):
    """Una sesión de consumo; termina cuando `stop` se activa o se pierde la conexión."""
    params = pika.ConnectionParameters(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port,
        credentials=pika.PlainCredentials(settings.rabbitmq_username, settings.rabbitmq_password),
        heartbeat=60,
    )
    with pika.BlockingConnection(params) as connection:
        channel = connection.channel()
        declare_topology(channel)
        channel.basic_qos(prefetch_count=1)
        connected.set()
        log.info("consumer_started", queue=QUEUE)
        try:
            for method, _properties, body in channel.consume(QUEUE, inactivity_timeout=1):
                if stop.is_set():
                    break
                if method is not None:
                    on_delivery(channel, method, body, settings, session_factory, catalog)
        finally:
            connected.clear()


def run(settings: Settings, session_factory, catalog, connected, stop) -> None:
    """Consume y reconecta con espera si RabbitMQ se cae."""
    while not stop.is_set():
        try:
            consume(settings, session_factory, catalog, connected, stop)
        except AMQPError as err:
            log.error("rabbitmq_unavailable", error=str(err))
            stop.wait(5)


def main() -> int:
    settings = Settings.from_env()
    configure_logging()
    setup_telemetry("report-worker")
    engine = make_engine(settings)
    migrate(engine)
    session_factory = make_session_factory(engine)

    stop, connected = threading.Event(), threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    serve(settings.http_port, lambda: connected.is_set() and is_db_up(session_factory))

    catalog = CatalogClient(settings.catalog_api_url, settings.http_timeout)
    try:
        run(settings, session_factory, catalog, connected, stop)
    finally:
        catalog.close()
    log.info("worker_stopped")
    return 0
