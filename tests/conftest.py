"""Shared fixtures.

DB tests run against a throwaway database ``finsight_test`` on the same
Postgres container (recreated once per test session, migrations applied).
Each test runs inside a transaction that is rolled back afterwards.

If Postgres is unreachable the DB tests FAIL (within a few seconds), so a
partial run can never pass for a green one ("78 passed, 28 skipped" looked like
success once). Set FINSIGHT_ALLOW_DB_SKIP=1 to skip them deliberately.

All financial values in tests are SYNTHETIC test fixtures, not real data.
"""

from __future__ import annotations

import os

os.environ["FINSIGHT_TRACING"] = "0"          # never send test runs to Langfuse

import pytest  # noqa: E402
from sqlalchemy import create_engine, text

from finsight.config import get_settings, load_universe
from finsight.ingest.companies import load_companies
from finsight.migrate import apply_migrations

TEST_DB = "finsight_test"


@pytest.fixture(scope="session")
def engine():
    settings = get_settings()
    admin = create_engine(settings.database_url("postgres"), isolation_level="AUTOCOMMIT",
                          connect_args={"connect_timeout": 3})
    try:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {TEST_DB}"))
    except Exception as e:
        msg = (f"Postgres not reachable ({type(e).__name__}). Start Docker Desktop "
               r"(%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe), then: docker compose up -d")
        if os.getenv("FINSIGHT_ALLOW_DB_SKIP") == "1":
            pytest.skip(msg)
        pytest.fail(msg + "   [set FINSIGHT_ALLOW_DB_SKIP=1 to skip DB tests on purpose]", pytrace=False)
    finally:
        admin.dispose()
    eng = create_engine(settings.database_url(TEST_DB), future=True)
    apply_migrations(eng)
    with eng.begin() as c:
        load_companies(c, load_universe())
    yield eng
    eng.dispose()


@pytest.fixture()
def conn(engine):
    with engine.connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()
