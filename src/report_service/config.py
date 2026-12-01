"""Configuración por variables de entorno. Los valores por defecto sirven para correr en local."""

import os
from dataclasses import dataclass

from sqlalchemy.engine import URL, make_url


@dataclass(frozen=True)
class Settings:
    db_url: str = "postgresql://report:report@localhost:5432/report"
    db_username: str | None = None
    db_password: str | None = None
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_username: str = "guest"
    rabbitmq_password: str = "guest"
    catalog_api_url: str = "http://localhost:8080"
    order_api_url: str = "http://localhost:8081"
    http_port: int = 8000
    http_timeout: float = 3.0  # segundos, para las llamadas a catalog-api y order-api
    max_attempts: int = 3  # intentos por mensaje antes de mandarlo a la DLQ
    retry_backoff: float = 1.0  # segundos; se multiplica por el número de intento

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ.get
        defaults = cls()
        return cls(
            db_url=env("DB_URL", defaults.db_url),
            db_username=env("DB_USERNAME"),
            db_password=env("DB_PASSWORD"),
            rabbitmq_host=env("RABBITMQ_HOST", defaults.rabbitmq_host),
            rabbitmq_port=int(env("RABBITMQ_PORT", defaults.rabbitmq_port)),
            rabbitmq_username=env("RABBITMQ_USERNAME", defaults.rabbitmq_username),
            rabbitmq_password=env("RABBITMQ_PASSWORD", defaults.rabbitmq_password),
            catalog_api_url=env("CATALOG_API_URL", defaults.catalog_api_url),
            order_api_url=env("ORDER_API_URL", defaults.order_api_url),
            http_port=int(env("PORT", defaults.http_port)),
            http_timeout=float(env("HTTP_TIMEOUT_SECONDS", defaults.http_timeout)),
            retry_backoff=float(env("RETRY_BACKOFF_SECONDS", defaults.retry_backoff)),
        )

    @property
    def sqlalchemy_url(self) -> URL:
        """URL para SQLAlchemy. Acepta también el estilo JDBC (`jdbc:postgresql://...`)."""
        url = make_url(self.db_url.removeprefix("jdbc:"))
        if url.drivername in ("postgresql", "postgres"):
            url = url.set(drivername="postgresql+psycopg")
        if self.db_username:
            url = url.set(username=self.db_username)
        if self.db_password:
            url = url.set(password=self.db_password)
        return url
