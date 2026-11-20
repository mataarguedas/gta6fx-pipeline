"""Shared fixtures. Postgres fixtures are only used by tests marked ``integration``.

Integration tests create a throwaway database next to the one in
``TEST_DATABASE_URL`` (falling back to ``DATABASE_URL``, then the local docker
compose DB), migrate it to head, and drop it at the end of the session.
"""

import os
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, make_url, text

from gta6fx.config.settings import LOCAL_DATABASE_URL, normalize_database_url
from gta6fx.db import migrate
from gta6fx.db.memory import memory_repos
from gta6fx.db.models import Base
from gta6fx.db.postgres import make_engine, postgres_repos
from gta6fx.db.repositories import Repositories


def _base_url() -> str:
    raw = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    return normalize_database_url(raw or LOCAL_DATABASE_URL)


@pytest.fixture(scope="session")
def pg_admin_url() -> str:
    return _base_url()


@pytest.fixture(scope="session")
def make_temp_db(pg_admin_url: str) -> Iterator[object]:
    """Factory: create an empty database and return its URL. All are dropped at the end."""
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    created: list[str] = []

    def _create() -> str:
        name = f"gta6fx_test_{uuid.uuid4().hex[:10]}"
        try:
            with admin.connect() as conn:
                conn.execute(text(f'CREATE DATABASE "{name}"'))
        except Exception as exc:  # pragma: no cover - environment problem
            pytest.fail(
                "integration tests need Postgres: run "
                "`docker compose -f infra/docker-compose.yml up -d db` "
                f"({type(exc).__name__})"
            )
        created.append(name)
        return make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)

    yield _create
    with admin.connect() as conn:
        for name in created:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def pg_url(make_temp_db: object) -> str:
    """A database migrated to head, shared by the integration session."""
    url: str = make_temp_db()  # type: ignore[operator]
    migrate.upgrade(url)
    return url


@pytest.fixture(scope="session")
def pg_engine(pg_url: str) -> Iterator[Engine]:
    engine = make_engine(pg_url)
    yield engine
    engine.dispose()


def truncate_all(engine: Engine) -> None:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def clean_pg(pg_engine: Engine) -> Engine:
    """The shared test database, emptied."""
    truncate_all(pg_engine)
    return pg_engine


@pytest.fixture(
    params=["memory", pytest.param("postgres", marks=pytest.mark.integration)],
)
def repos(request: pytest.FixtureRequest) -> Repositories:
    """The same behavioral suite runs against every backend."""
    if request.param == "memory":
        return memory_repos()
    engine: Engine = request.getfixturevalue("pg_engine")
    truncate_all(engine)
    return postgres_repos(engine)
