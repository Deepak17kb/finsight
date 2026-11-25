"""Extract headline figures from PDFs, load them (source='pdf') and cross-check against XBRL.

Reads:
  data/pdfs/<SYMBOL>/FY<YYYY>_annual_report.pdf          (consolidated P&L, current + previous year)
  data/pdfs/<SYMBOL>/results/FY<YYYY>_Q<n>_results.pdf   (quarterly results statements, optional)
Usage:  .venv\\Scripts\\python.exe scripts\\parse_pdfs.py
"""

from __future__ import annotations

import re
import sys

from finsight.config import DATA_DIR
from finsight.crosscheck import run_crosscheck
from finsight.db import get_engine
from finsight.ingest.pdf_financials import parse_annual_report, parse_results_pdf
from finsight.ingest.pdf_load import load_annual_report, load_results
from finsight.migrate import apply_migrations

CRORE = 1e7


def main() -> int:
    import argparse

    from sqlalchemy import text

    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete all source='pdf' facts and PDF load runs first")
    args = ap.parse_args()
    engine = get_engine()
    apply_migrations(engine)
    if args.reset:
        with engine.begin() as conn:
            n = conn.execute(text("DELETE FROM financial_facts WHERE source = 'pdf'")).rowcount
            conn.execute(text("DELETE FROM ingest_runs WHERE loader IN ('pdf_annual_report', 'pdf_results')"))
            conn.execute(text("DELETE FROM data_quality_flags WHERE flag_type = 'xbrl_pdf_mismatch'"))
        print(f"reset: removed {n} pdf facts")
    pdfs = DATA_DIR / "pdfs"
    problems = 0

    print("Annual reports:")
    for p in sorted(pdfs.glob("*/FY20[0-9][0-9]_annual_report.pdf"), key=lambda p: (p.name, p.parent.name)):
        rf = parse_annual_report(p.parent.name, int(p.name[2:6]), p)
        with engine.begin() as conn:
            counts = load_annual_report(conn, rf)
        ex = rf.extracted
        if ex is None:
            problems += 1
            print(f"  {p.parent.name:<11} FY{rf.fiscal_year}: consolidated P&L NOT FOUND")
            continue
        print(f"  {p.parent.name:<11} FY{rf.fiscal_year}: page {ex.page:>3} ({ex.unit}), {len(ex.current)}+{len(ex.previous)} figures,"
              f" known_at {rf.known_at} [{rf.known_at_basis}]  {counts}"
              + (f"  damaged-in-PDF: {sorted(ex.corrupt)}" if ex.corrupt else ""))

    results = sorted(pdfs.glob("*/results/FY20[0-9][0-9]_Q[1-4]_results.pdf"))
    if results:
        print("Quarterly results PDFs:")
    for p in results:
        m = re.match(r"FY(\d{4})_Q(\d)_results\.pdf", p.name)
        rs = parse_results_pdf(p.parent.parent.name, int(m.group(1)), int(m.group(2)), p)
        with engine.begin() as conn:
            counts = load_results(conn, rs)
        got = {f"{pt[0][0]}FY{pt[1]}" + (f"Q{pt[2]}" if pt[2] else ""): sorted(v) for pt, v in rs.periods.items() if v}
        print(f"  {rs.symbol:<11} {p.name}: page {rs.page}, known_at {rs.known_at} [{rs.known_at_basis}]  {counts}\n      {got}")

    with engine.begin() as conn:
        cc = run_crosscheck(conn)
    print(f"\nXBRL vs PDF cross-check: {cc.compared} figure pairs compared, {cc.matched} match, {len(cc.mismatches)} mismatch")
    for m in cc.mismatches:
        d = m["details"]
        per = f"FY{m['fiscal_year']}" + (f" Q{m['fiscal_quarter']}" if m["fiscal_quarter"] else "")
        scale = 1 if m["metric"].startswith("eps") else CRORE
        status = "PREFER PDF" if d["prefer"] == "pdf" else ("explained" if d.get("resolved") else "OPEN")
        print(f"  {m['symbol']:<11} {m['metric']:<18} {per:<11} xbrl {m['xbrl'] / scale:>12,.2f}  pdf {m['pdf'] / scale:>12,.2f}"
              f"  ({d['pct_diff']:+.2f}%)  {status:<10} [{m['pdf_ref'].split('#')[1].split('&')[0]}]")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
