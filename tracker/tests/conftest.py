import os
import uuid

import psycopg
import pytest

from tracker.store import connect

SERVER = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres")


@pytest.fixture
def url():
    """An empty database, removed after the test."""
    schema = "test_" + uuid.uuid4().hex
    with psycopg.connect(SERVER, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        yield f"{SERVER}?options=-csearch_path%3D{schema}"
        db.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def store(url):
    with connect(url) as s:
        s.create_tables()
        yield s
