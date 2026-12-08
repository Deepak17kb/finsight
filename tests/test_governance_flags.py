"""Governance red-flag rules on SYNTHETIC rows (test DB, rolled back): severity, evidence and point in time."""

from __future__ import annotations

from datetime import date

from sqlalchemy import text

from finsight.analysis.governance_flags import red_flags, risk_panel


def _event(conn, sym, d, etype, scope="company"):
    conn.execute(text("INSERT INTO governance_events (symbol, event_date, event_type, scope, title, source, source_url) "
                      "VALUES (:s, :d, :t, :sc, 'synthetic', 'test', 'https://example.test/x')"),
                 {"s": sym, "d": d, "t": etype, "sc": scope})


def _shp(conn, sym, quarter_end, known, pct, pledged=False):
    conn.execute(text("INSERT INTO shareholding (symbol, period_end, known_at, record_id, promoter_pct, "
                      "promoter_pledged, promoter_ndu, promoter_other_encumbrance, xbrl_url) "
                      "VALUES (:s, :q, :k, :r, :p, :pl, false, false, 'https://example.test/shp')"),
                 {"s": sym, "q": quarter_end, "k": known, "r": f"{sym}-{quarter_end}", "p": pct, "pl": pledged})


def test_statutory_auditor_resignation_is_high_and_point_in_time(conn):
    _event(conn, "WIPRO", date(2025, 3, 1), "auditor_resignation")
    _event(conn, "WIPRO", date(2025, 4, 1), "auditor_resignation", scope="subsidiary")
    flags = red_flags(conn, "WIPRO", date(2025, 6, 30))
    assert [(f.rule, f.severity) for f in flags] == [("auditor_resignation", "high"), ("auditor_resignation", "medium")]
    assert flags[0].evidence[0].ref == "https://example.test/x"
    assert red_flags(conn, "WIPRO", date(2025, 2, 28)) == []                 # not yet public
    assert red_flags(conn, "WIPRO", date(2029, 1, 1)) == []                  # older than the look-back


def test_promoter_stake_drop_and_exit(conn):
    q = [date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31), date(2025, 3, 31), date(2025, 6, 30)]
    for d, pct in zip(q, [50, 48, 46, 44, 38]):
        _shp(conn, "TECHM", d, d.replace(day=15, month=d.month % 12 + 1, year=d.year + (d.month == 12)), pct)
    f = red_flags(conn, "TECHM", date(2025, 8, 1))
    assert len(f) == 1 and f[0].severity == "high" and "12.0 pp" in f[0].title and len(f[0].evidence) == 2
    assert red_flags(conn, "TECHM", date(2025, 7, 1)) == []                  # the 5th quarter not yet filed
    for d, pct in zip(q, [20, 20, 20, 20, 0]):
        _shp(conn, "LTTS", d, d.replace(day=15, month=d.month % 12 + 1, year=d.year + (d.month == 12)), pct)
    f = red_flags(conn, "LTTS", date(2025, 8, 1))
    assert f[0].severity == "medium" and "exited" in f[0].title


def test_encumbrance_is_sized_by_the_pledge_database(conn):
    _shp(conn, "CYIENT", date(2025, 6, 30), date(2025, 7, 15), 40, pledged=True)
    conn.execute(text("INSERT INTO pledge_snapshots (symbol, as_of, known_at, raw, promoter_encumbered_pct_of_promoter) "
                      "VALUES ('CYIENT', '2025-07-31', '2025-08-01', '{}', 62.5)"))
    f = red_flags(conn, "CYIENT", date(2025, 9, 1))
    assert f[0].rule == "promoter_encumbrance" and f[0].severity == "high" and "62.5%" in f[0].title
    panel = {r["symbol"]: r for r in risk_panel(conn, date(2025, 9, 1))}
    assert panel["CYIENT"]["score"] == 3 and panel["CYIENT"]["high"] == 1
