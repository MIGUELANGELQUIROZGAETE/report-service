"""Fixtures compartidas: una BD SQLite en memoria con el esquema de los modelos."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from report_service.db import make_session_factory
from report_service.models import Base


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield make_session_factory(engine)
    engine.dispose()
