"""Load governance data for the universe (shareholding, pledges, board snapshots, auditor events, audit reports).

Usage:
  .venv\\Scripts\\python.exe scripts\\fetch_governance.py                 # all companies
  .venv\\Scripts\\python.exe scripts\\fetch_governance.py --symbols TANLA
  .venv\\Scripts\\python.exe scripts\\fetch_governance.py --announce-from 2025   # daily update: recent years only
Raw XBRL is cached in data/xbrl_governance/<SYMBOL>/. Re-runs are idempotent.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy import text

from finsight.config import DATA_DIR, load_universe
from finsight.crosscheck import load_known_issues
from finsight.db import get_engine
from finsight.ingest import governance as g
from finsight.ingest.companies import load_companies
from finsight.migrate import apply_migrations

ANNOUNCE_FROM_YEAR = 2018


def load_company(engine, symbol: str, nse: str, s, announce_from: int = ANNOUNCE_FROM_YEAR) -> Counter:
    c = Counter()
    # 1. shareholding pattern + SHP encumbrance flags
    rows = g.parse_shareholding_master(symbol, s.get(f"{g.NSE}/corporate-share-holdings-master",
                                                      params={"index": "equities", "symbol": nse}, timeout=60).json())
    for r in rows:
        if r.xbrl_url and r.period_end >= date(2018, 1, 1):
            try:
                flags = g.parse_shp_flags(g.fetch_xml(r.xbrl_url, symbol, s))
                r.promoter_pledged, r.promoter_ndu, r.promoter_other_encumbrance = (
                    flags["promoter_pledged"], flags["promoter_ndu"], flags["promoter_other_encumbrance"])
            except Exception as e:
                c["shp_xbrl_errors"] += 1
                logging.warning("%s SHP %s: %s", symbol, r.xbrl_url, e)
    with engine.begin() as conn:
        c["shareholding"] += g.upsert_shareholding(conn, rows)
    # 2. pledge snapshot
    p = g.parse_pledge(symbol, s.get(f"{g.NSE}/corporate-pledgedata", params={"index": "equities", "symbol": nse}, timeout=60).json())
    if p:
        with engine.begin() as conn:
            c["pledge"] += g.insert_pledge(conn, p)
    # 3. board snapshots (Integrated Filing - Governance)
    gov = s.get(f"{g.NSE}/integrated-filing-results", params={"symbol": nse, "type": "Integrated Filing- Governance"},
                timeout=60).json().get("data", [])
    for f in gov:
        url = (f.get("xbrl") or "").strip()
        qe, known = g._d(f.get("qe_Date")), g._d(f.get("broadcast_Date"))
        if not url.endswith(".xml") or not qe or not known:
            continue
        try:
            b = g.parse_governance_xbrl(g.fetch_xml(url, symbol, s))
        except Exception as e:
            c["gov_xbrl_errors"] += 1
            logging.warning("%s governance %s: %s", symbol, url, e)
            continue
        with engine.begin() as conn:
            c["board"] += g.upsert_board(conn, {**b, "symbol": symbol, "quarter_end": qe, "known_at": known,
                                                "filing_kind": f.get("type_Sub") or "New", "xbrl_url": url})
    # 4. auditor announcements, one calendar year per request
    for year in range(announce_from, date.today().year + 1):
        try:
            anns = s.get(f"{g.NSE}/corporate-announcements", timeout=90, params={
                "index": "equities", "symbol": nse, "from_date": f"01-01-{year}", "to_date": f"31-12-{year}"}).json()
        except Exception as e:
            c["announce_errors"] += 1
            logging.warning("%s announcements %s: %s", symbol, year, e)
            continue
        with engine.begin() as conn:
            for a in anns if isinstance(anns, list) else []:
                ev = g.classify_announcement(symbol, a)
                if ev:
                    c[ev.event_type] += g.insert_event(conn, ev, "nse_announcement")
        time.sleep(0.2)
    return c


def load_audit_reports(engine) -> Counter:
    """Auditor + opinion for every results XBRL already loaded (cached files; no network)."""
    c = Counter()
    with engine.connect() as conn:
        filings = conn.execute(text("""
            SELECT DISTINCT ON (url) url, symbol, known_at, consolidated, period_end FROM (
                SELECT split_part(f.source_ref, '#', 1) AS url, f.symbol, f.known_at, f.consolidated,
                       (r.details->>'period_end')::date AS period_end
                FROM financial_facts f
                JOIN ingest_runs r ON r.loader = 'xbrl' AND r.target = split_part(f.source_ref, '#', 1) AND r.status = 'ok'
                WHERE f.source = 'xbrl') x ORDER BY url""")).mappings().all()
    reports = []
    for f in filings:
        path = DATA_DIR / "xbrl" / f["symbol"] / f["url"].rsplit("/", 1)[-1]
        if not path.exists():
            c["missing_cache"] += 1
            continue
        info = g.parse_audit_info(path.read_bytes())
        if not info:
            c["no_audit_info"] += 1
            continue
        reports.append({**info, "symbol": f["symbol"], "period_end": f["period_end"], "consolidated": f["consolidated"],
                        "known_at": f["known_at"], "source_ref": f["url"]})
    c["opinion_corrected"] = g.apply_opinion_corrections(reports, load_known_issues())
    with engine.begin() as conn:
        # Derived events are rebuilt from the reports every run, so a correction also removes a stale event.
        conn.execute(text("DELETE FROM governance_events WHERE source = 'derived:audit_reports'"
                          " AND event_type = 'modified_audit_opinion'"))
        for r in reports:
            c["audit_reports"] += g.upsert_audit_report(conn, r)
        for r in reports:
            if r["opinion"] == "modified":
                c["modified_opinion"] += g.insert_event(conn, g.Event(
                    r["symbol"], r["known_at"], "modified_audit_opinion", "Modified audit opinion / qualification",
                    r["source_ref"], details={"period_end": str(r["period_end"]), "text": r["opinion_text"]}),
                    "derived:audit_reports")
        by_sym: dict[str, list] = {}
        for r in reports:
            if r["consolidated"]:
                by_sym.setdefault(r["symbol"], []).append(r)
        for sym, rs in by_sym.items():
            for ev in g.derive_auditor_changes(rs):
                c["auditor_firm_changed"] += g.insert_event(conn, ev, "derived:audit_reports")
    return c


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*")
    ap.add_argument("--announce-from", type=int, default=ANNOUNCE_FROM_YEAR,
                    help="first calendar year of announcements to ask NSE for (events are only ever added)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    universe = load_universe()
    engine = get_engine()
    apply_migrations(engine)
    with engine.begin() as conn:
        load_companies(conn, universe)
    companies = [c for c in universe.companies if not args.symbols or c.symbol in {x.upper() for x in args.symbols}]
    s = g.session()
    for co in companies:
        try:
            c = load_company(engine, co.symbol, co.yf_ticker.removesuffix(".NS"), s, args.announce_from)
            print(f"{co.symbol:<12} " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())))
        except Exception as e:
            print(f"{co.symbol:<12} FAILED: {type(e).__name__}: {e}")
    print("audit reports (from cached results XBRL):", dict(load_audit_reports(engine)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
