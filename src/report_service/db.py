"""Acceso a la base de datos: engine, sesiones, migraciones y chequeo de salud."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from report_service.config import Settings

SessionFactory = sessionmaker[Session]


def make_engine(settings: Settings) -> Engine:
    url = settings.sqlalchemy_url
    # Sin timeout de conexión, /metrics y /health/ready se cuelgan si la BD cae.
    connect_args = {"connect_timeout": 5} if url.get_backend_name() == "postgresql" else {}
    return create_engine(url, pool_pre_ping=True, connect_args=connect_args)


def make_session_factory(engine: Engine) -> SessionFactory:
    return sessionmaker(engine, expire_on_commit=False)


def migrate(engine: Engine) -> None:
    """Aplica las migraciones pendientes (`alembic upgrade head`)."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def is_db_up(session_factory: SessionFactory) -> bool:
    try:
        with session_factory() as session:
            session.execute(text("SELECT 1"))
    except Exception:
        return False
    return True
