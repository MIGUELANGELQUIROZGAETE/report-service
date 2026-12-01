"""Infraestructura: configuración, migraciones, logs, health del worker y telemetría."""

import io
import json
import logging
import threading

import httpx
import structlog
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from report_service import health
from report_service.config import Settings
from report_service.db import make_engine, migrate
from report_service.logs import bind_trace_id, configure_logging
from report_service.models import Base
from report_service.telemetry import setup_telemetry


def test_settings_por_defecto_sirven_en_local(monkeypatch):
    for name in ("DB_URL", "DB_USERNAME", "DB_PASSWORD", "RABBITMQ_HOST", "PORT"):
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.sqlalchemy_url.render_as_string(hide_password=False) == (
        "postgresql+psycopg://report:report@localhost:5432/report"
    )
    assert (settings.rabbitmq_host, settings.http_port) == ("localhost", 8000)


def test_settings_lee_el_entorno_y_acepta_url_estilo_jdbc(monkeypatch):
    monkeypatch.setenv("DB_URL", "jdbc:postgresql://db.local:5432/reportes")
    monkeypatch.setenv("DB_USERNAME", "app")
    monkeypatch.setenv("DB_PASSWORD", "p@ss")
    monkeypatch.setenv("RABBITMQ_PORT", "5673")

    settings = Settings.from_env()

    assert str(settings.sqlalchemy_url) == "postgresql+psycopg://app:***@db.local:5432/reportes"
    assert settings.sqlalchemy_url.password == "p@ss"
    assert settings.rabbitmq_port == 5673


def test_migraciones_crean_el_esquema_de_los_modelos(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'report.db'}")

    migrate(engine)
    migrate(engine)  # volver a correr no rompe

    assert set(inspect(engine).get_table_names()) >= {
        "processed_event",
        "order_fact",
        "daily_report",
    }
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert diff == []  # modelos y migración no se han desviado
    engine.dispose()


def test_logs_son_json_e_incluyen_trace_id():
    salida = io.StringIO()
    configure_logging()
    logging.getLogger().handlers[0].stream = salida
    trace_id = bind_trace_id("00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01")

    structlog.get_logger().info("hola", orden=1)
    logging.getLogger("uvicorn.error").warning("de otra librería")

    lineas = [json.loads(linea) for linea in salida.getvalue().splitlines()]
    assert trace_id == "0af7651916cd43dd8448eb211c80319c"
    assert [(linea["event"], linea["trace_id"]) for linea in lineas] == [
        ("hola", trace_id),
        ("de otra librería", trace_id),
    ]
    assert lineas[0]["level"] == "info"
    assert "timestamp" in lineas[0]


def test_trace_id_nuevo_si_no_hay_traceparent():
    assert len(bind_trace_id()) == 32
    assert bind_trace_id("basura") != bind_trace_id("basura")


def test_health_del_worker_live_ready_y_metrics():
    listo = threading.Event()
    server = health.serve(0, listo.is_set)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert httpx.get(f"{base}/health/live").status_code == 200
        assert httpx.get(f"{base}/health/ready").status_code == 503
        listo.set()
        assert httpx.get(f"{base}/health/ready").status_code == 200
        metrics = httpx.get(f"{base}/metrics").text
        assert "report_events_processed_total" in metrics
        assert "report_events_failed_total" in metrics
        assert "report_events_dead_lettered_total" in metrics
        assert httpx.get(f"{base}/otra").status_code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_telemetria_apagada_sin_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)

    assert setup_telemetry("report-api") is False


def test_make_engine_usa_la_url_de_settings():
    engine = make_engine(Settings(db_url="sqlite://"))

    assert engine.dialect.name == "sqlite"
    engine.dispose()
