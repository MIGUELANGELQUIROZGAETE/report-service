"""Entorno de Alembic. Usa la conexión que pasa db.migrate() o, desde la CLI, DB_URL."""

from alembic import context
from sqlalchemy import create_engine, text

from report_service.config import Settings
from report_service.models import Base


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        if connection.dialect.name == "postgresql":
            # Si api, worker y cron arrancan a la vez, solo uno migra; los demás esperan.
            connection.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        context.run_migrations()


shared_connection = context.config.attributes.get("connection")
if shared_connection is not None:
    _run(shared_connection)
else:
    with create_engine(Settings.from_env().sqlalchemy_url).begin() as cli_connection:
        _run(cli_connection)
