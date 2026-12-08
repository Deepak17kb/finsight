"""Bitemporal fact store: as-of queries, restatements, idempotency, conflicts.

All values below are synthetic fixtures, not real company figures.
"""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from finsight.facts import Fact, UpsertResult, as_of, facts_frame, upsert_fact
from finsight.schema import data_quality_flags, financial_facts

pytestmark = pytest.mark.db


def fact(value, known_at, **kw) -> Fact:
    base = dict(
        symbol="TCS", metric="revenue", period_type="quarter", fiscal_year=2026, fiscal_quarter=1,
        value=Decimal(str(value)), known_at=known_at, source="xbrl", source_ref="test",
    )
    return Fact(**(base | kw))


def values_as_of(conn, on):
    return [float(r.value) for r in conn.execute(as_of(select(financial_facts.c.value), on))]


def test_insert_then_idempotent(conn):
    assert upsert_fact(conn, fact(100, date(2025, 7, 10))) == UpsertResult.INSERTED
    assert upsert_fact(conn, fact(100, date(2025, 7, 10))) == UpsertResult.UNCHANGED
    # a later filing repeating the same figure keeps the original known_at
    assert upsert_fact(conn, fact("100.00", date(2026, 4, 20))) == UpsertResult.UNCHANGED
    rows = conn.execute(select(financial_facts)).all()
    assert len(rows) == 1 and rows[0].known_at == date(2025, 7, 10)
    assert rows[0].valid_from == date(2025, 4, 1) and rows[0].valid_to == date(2025, 6, 30)


def test_restatement_and_as_of(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    assert upsert_fact(conn, fact(95, date(2026, 4, 20))) == UpsertResult.RESTATED

    assert values_as_of(conn, date(2025, 7, 9)) == []          # not public yet
    assert values_as_of(conn, date(2025, 7, 10)) == [100.0]    # published that day
    assert values_as_of(conn, date(2026, 4, 19)) == [100.0]    # day before restatement
    assert values_as_of(conn, date(2026, 4, 20)) == [95.0]     # restated value
    assert values_as_of(conn, date(2030, 1, 1)) == [95.0]

    old, new = conn.execute(select(financial_facts).order_by(financial_facts.c.known_at)).all()
    assert old.superseded_at == date(2026, 4, 20) and new.superseded_at is None


def test_sql_function_matches_python_as_of(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    upsert_fact(conn, fact(95, date(2026, 4, 20)))
    for d in (date(2025, 7, 9), date(2025, 7, 10), date(2026, 4, 19), date(2026, 4, 20)):
        sql_vals = [float(v) for v in conn.execute(text("SELECT value FROM facts_as_of(:d)"), {"d": d}).scalars()]
        assert sql_vals == values_as_of(conn, d)


def test_two_restatements_chain(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    upsert_fact(conn, fact(95, date(2026, 4, 20)))
    upsert_fact(conn, fact(97, date(2027, 4, 22)))
    assert values_as_of(conn, date(2026, 12, 31)) == [95.0]
    assert values_as_of(conn, date(2027, 5, 1)) == [97.0]
    assert conn.execute(text("SELECT count(*) FROM financial_facts WHERE superseded_at IS NULL")).scalar_one() == 1


def test_backdating_same_value(conn):
    upsert_fact(conn, fact(100, date(2026, 4, 20)))  # first seen in a later filing
    assert upsert_fact(conn, fact(100, date(2025, 7, 10))) == UpsertResult.BACKDATED
    assert values_as_of(conn, date(2025, 8, 1)) == [100.0]


def test_conflicting_older_value_is_flagged_not_written(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    assert upsert_fact(conn, fact(90, date(2025, 7, 10))) == UpsertResult.CONFLICT
    assert values_as_of(conn, date(2030, 1, 1)) == [100.0]
    flag = conn.execute(select(data_quality_flags)).one()
    assert flag.flag_type == "conflicting_version"
    assert float(flag.value_a) == 100 and float(flag.value_b) == 90


def test_reloading_an_older_document_after_a_restatement_is_unchanged(conn):
    """Loaders re-run in any order (e.g. after a parser-version bump) must not flag their own history."""
    assert upsert_fact(conn, fact(100, date(2025, 7, 10))) == UpsertResult.INSERTED
    assert upsert_fact(conn, fact(105, date(2025, 10, 10))) == UpsertResult.RESTATED
    assert upsert_fact(conn, fact(100, date(2025, 7, 10))) == UpsertResult.UNCHANGED      # the old document again
    assert upsert_fact(conn, fact(100, date(2025, 8, 1))) == UpsertResult.UNCHANGED       # seen again, still before 105
    assert upsert_fact(conn, fact(99, date(2025, 7, 10))) == UpsertResult.CONFLICT        # a genuinely different value
    assert len(conn.execute(select(data_quality_flags)).all()) == 1
    assert values_as_of(conn, date(2025, 9, 1)) == [100.0] and values_as_of(conn, date(2026, 1, 1)) == [105.0]


def test_sources_are_separate_versions(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10), source="xbrl"))
    assert upsert_fact(conn, fact(101, date(2025, 7, 10), source="pdf")) == UpsertResult.INSERTED
    df = facts_frame(conn, date(2026, 1, 1))
    assert len(df) == 1 and df.loc[0, "source"] == "xbrl"          # xbrl preferred
    assert len(facts_frame(conn, date(2026, 1, 1), one_source=False)) == 2


def test_annual_and_quarter_keys_do_not_collide(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    upsert_fact(conn, fact(400, date(2026, 4, 20), period_type="annual", fiscal_quarter=None))
    df = facts_frame(conn, date(2026, 5, 1))
    assert sorted(df["value"]) == [100.0, 400.0]


def test_db_enforces_one_current_version(conn):
    upsert_fact(conn, fact(100, date(2025, 7, 10)))
    with pytest.raises(IntegrityError):
        conn.execute(
            text(
                "INSERT INTO financial_facts (symbol, metric, period_type, fiscal_year, fiscal_quarter,"
                " value, valid_from, valid_to, known_at, source)"
                " VALUES ('TCS','revenue','quarter',2026,1,1,'2025-04-01','2025-06-30','2025-08-01','xbrl')"
            )
        )


def test_model_rejects_lookahead_and_bad_input():
    with pytest.raises(ValidationError, match="cannot be public before"):
        fact(100, date(2025, 6, 30))          # known on the last day of the quarter
    with pytest.raises(ValidationError, match="unknown metric"):
        fact(100, date(2025, 7, 10), metric="made_up_metric")
    with pytest.raises(ValidationError, match="fiscal_quarter is required"):
        fact(100, date(2026, 4, 20), period_type="annual")
