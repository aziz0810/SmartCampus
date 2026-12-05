"""Fixtures for the official-document API tests (PostgreSQL rolled back, files in memory)."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.documents import get_file_storage
from app.db import get_db
from app.main import app
from app.storage.memory import MemoryStorage
from tests.models.pg_helpers import connect_or_skip


@pytest.fixture(scope="module")
def pg_engine():
    engine = connect_or_skip()
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(pg_engine) -> Iterator[Session]:
    connection = pg_engine.connect()
    transaction = connection.begin()
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def storage() -> MemoryStorage:
    return MemoryStorage()


@pytest.fixture
def client(db_session: Session, storage: MemoryStorage) -> Iterator[TestClient]:
    def override_get_db() -> Iterator[Session]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_file_storage] = lambda: storage
    with patch("app.lifespan.purge_expired_visitor_sessions"):
        with TestClient(app) as test_client:
            yield test_client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_file_storage, None)
