"""The hosted demo: what its data snapshot contains, the loader, the hourly cap and the coverage wording.
All values are SYNTHETIC test fixtures."""

from __future__ import annotations

import csv
import gzip
import io
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

from finsight import demo_data
from finsight.config import get_settings, load_universe
from finsight.ingest.companies import load_companies
from finsight.migrate import apply_migrations

SRC, DST = "finsight_demo_src_test", "finsight_demo_dst_test"
N_COMPANIES = len(load_universe().companies)


def _fresh(name: str):
    s = get_settings()
    admin = create_engine(s.database_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    return create_engine(s.database_url(name), future=True)


def _drop(*names: str) -> None:
    admin = create_engine(get_settings().database_url("postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        for n in names:
            c.execute(text(f"DROP DATABASE IF EXISTS {n} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture()
def snapshot(engine, tmp_path):          # engine: Postgres must be up (conftest)
    src = _fresh(SRC)
    apply_migrations(src)
    with src.begin() as c:
        load_companies(c, load_universe())
        c.execute(text("""INSERT INTO pledge_snapshots (symbol, as_of, known_at, promoter_holding_pct, raw)
                          VALUES ('TCS', '2026-09-30', '2026-10-20', 70.0, '{"nse": "raw reply"}')"""))
        c.execute(text("""INSERT INTO financial_facts (symbol, metric, period_type, fiscal_year, consolidated, value,
                          unit, valid_from, valid_to, known_at, source)
                          VALUES ('TCS', 'revenue', 'annual', 2026, true, 1234.5, 'INR_crore', '2025-04-01',
                                  '2026-03-31', '2026-04-15', 'xbrl')"""))
        c.execute(text("""INSERT INTO ingest_runs (loader, target, status, details, finished_at)
                          VALUES ('xbrl', 'data/xbrl/TCS/secret_path.xml', 'ok', '{"log": "x"}', '2026-12-01')"""))
    out = tmp_path / "demo"
    manifest = demo_data.export(src, out)
    src.dispose()
    try:
        yield out, manifest
    finally:
        _drop(SRC, DST)


def test_snapshot_ships_no_documents_raw_replies_or_logs(snapshot):
    out, manifest = snapshot
    files = {p.name for p in out.iterdir()}
    assert files == {f"{t}.csv.gz" for t in demo_data.TABLES} | {"manifest.json"}
    assert not set(demo_data.TABLES) & set(demo_data.NOT_SHIPPED)
    companies = gzip.decompress((out / "companies.csv.gz").read_bytes()).decode()
    rows = list(csv.DictReader(io.StringIO(companies)))
    assert len(rows) == N_COMPANIES and {r["doc_coverage"] for r in rows} == {"f"}
    pledges = gzip.decompress((out / "pledge_snapshots.csv.gz").read_bytes()).decode()
    assert "raw reply" not in pledges
    assert manifest["data_as_of"].startswith("2026-12-01")


def test_snapshot_loads_into_an_empty_database(snapshot):
    out, manifest = snapshot
    dst = _fresh(DST)
    try:
        counts = demo_data.load(dst, out)
        assert counts["companies"] == N_COMPANIES and counts["financial_facts"] == 1
        with dst.connect() as c:
            assert c.execute(text("SELECT count(*) FROM companies WHERE doc_coverage")).scalar() == 0
            assert c.execute(text("SELECT value FROM financial_facts")).scalar() == 1234.5
            runs = c.execute(text("SELECT loader, target FROM ingest_runs")).all()
            assert runs == [("demo_snapshot", "all")]                     # no loader logs or file paths
            # the id sequence continues after the loaded rows
            c.execute(text("""INSERT INTO financial_facts (symbol, metric, period_type, fiscal_year, consolidated,
                              value, unit, valid_from, valid_to, known_at, source) VALUES ('TCS', 'revenue',
                              'annual', 2025, true, 1, 'INR_crore', '2024-04-01', '2025-03-31', '2025-04-15', 'xbrl')"""))
    finally:
        dst.dispose()


def test_a_tampered_snapshot_is_refused(snapshot):
    out, _ = snapshot
    m = json.loads((out / "manifest.json").read_text())
    m["tables"]["prices"]["sha256"] = "0" * 64
    (out / "manifest.json").write_text(json.dumps(m))
    dst = _fresh(DST)
    try:
        with pytest.raises(SystemExit, match="prices"):
            demo_data.load(dst, out)
    finally:
        dst.dispose()


def test_demo_caps_agent_runs_per_hour(monkeypatch):
    from finsight.api import app as api

    monkeypatch.setattr(api, "DEMO", True)
    monkeypatch.setattr(api, "DEMO_MAX_PER_HOUR", 2)
    monkeypatch.setattr(api, "_runs", __import__("collections").deque())
    api._rate_limit()
    api._rate_limit()
    with pytest.raises(HTTPException) as e:
        api._rate_limit()
    assert e.value.status_code == 429 and "2 questions an hour" in e.value.detail
    monkeypatch.setattr(api, "DEMO", False)
    api._rate_limit()                                      # the local system is never capped


def test_demo_coverage_reason_says_it_is_the_demo(monkeypatch):
    from finsight.rag import retrieval

    assert retrieval.no_documents_reason("Infosys").startswith("FinSight has financial and governance data")
    monkeypatch.setattr(retrieval, "DEMO", True)
    r = retrieval.no_documents_reason("Infosys")
    assert r.startswith("This hosted demo of FinSight") and "Infosys" in r
