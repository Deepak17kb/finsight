"""Record when each indexed document was filed with the exchange -> config/document_dates.yaml.

Reads NSE's annual-report list and corporate announcements for the doc-coverage
companies. Responses are cached in data/cache/ (gitignored) and reused; only the
derived dates are written to the repo. Re-run with --refresh after new documents arrive.

Usage:  .venv\\Scripts\\python.exe scripts\\fetch_document_dates.py [--refresh]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf  # noqa: E402
import yaml  # noqa: E402

from finsight.config import CACHE_DIR, DATA_DIR, load_universe  # noqa: E402
from finsight.fiscal import period_bounds  # noqa: E402
from finsight.ingest import governance as g  # noqa: E402
from finsight.ingest.document_dates import DATES_FILE  # noqa: E402
from finsight.ingest.pdf_financials import publication_date  # noqa: E402
from finsight.rag.chunking import call_date, document_paths, parse_doc_name  # noqa: E402

PAUSE = 1.0
# A transcript is filed within a few trading days of its call.
MAX_TRANSCRIPT_LAG = 14
_TRANSCRIPT = re.compile(r"transcript", re.I)
_NOT_EARNINGS = re.compile(r"annual general meeting|AI day|investor day|press conference only", re.I)


def _cached(path: Path, session, url: str, params: dict, refresh: bool):
    if refresh or not path.exists():
        r = session.get(url, params=params, timeout=90)
        r.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
        time.sleep(PAUSE)
    return json.loads(path.read_text(encoding="utf-8"))


def _dt(s: str | None) -> datetime | None:
    try:
        return datetime.strptime((s or "").strip().title(), "%d-%b-%Y %H:%M:%S")
    except ValueError:
        return None


def report_date(rows: list[dict], fy: int) -> datetime | None:
    """First broadcast of the annual report for fiscal year ``fy``."""
    times = [_dt(r.get("broadcast_dttm")) for r in rows if str(r.get("toYr")) == str(fy)]
    return min((t for t in times if t), default=None)


def transcript_date(anns: list[dict], call: date) -> datetime | None:
    """First transcript announcement on or after the call, within a few days of it."""
    times = []
    for a in anns:
        text = f"{a.get('desc', '')} {a.get('attchmntText', '')}"
        t = _dt(a.get("an_dt"))
        if t and _TRANSCRIPT.search(text) and not _NOT_EARNINGS.search(text) and call <= t.date() <= call + timedelta(days=MAX_TRANSCRIPT_LAG):
            times.append(t)
    return min(times, default=None)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="ask NSE again instead of using the cache")
    args = ap.parse_args()
    s = g.session()
    out: dict[str, dict] = {}
    for c in load_universe().companies:
        if not c.doc_coverage:
            continue
        sym = c.symbol
        ars = _cached(CACHE_DIR / "nse_annual_reports" / f"{sym}.json", s, f"{g.NSE}/annual-reports",
                      {"index": "equities", "symbol": sym}, args.refresh)
        ars = ars.get("data", ars) if isinstance(ars, dict) else ars
        anns: list[dict] = []
        for year in range(2025, date.today().year + 1):
            anns += _cached(CACHE_DIR / "nse_announcements" / f"{sym}_{year}.json", s, f"{g.NSE}/corporate-announcements",
                            {"index": "equities", "symbol": sym, "from_date": f"01-01-{year}", "to_date": f"31-12-{year}"},
                            args.refresh)
        for path in document_paths(DATA_DIR / "pdfs", {sym}):
            _, doc_type, fy, q = parse_doc_name(path)
            doc = pymupdf.open(path)
            end = period_bounds(fy, q)[1]
            call = call_date(doc, end) if q else None
            printed, basis = publication_date(doc, call - timedelta(days=1) if call else end)
            if doc_type == "annual_report":
                t = report_date(ars, fy)
                # the file's own cover letter proves an earlier filing than a later re-upload
                if t and basis == "cover_letter" and printed < t.date():
                    t = None
            else:
                t = transcript_date(anns, call) if call else None
            key = f"{sym}/{path.name}"
            if t:
                out[key] = {"public_on": t.date(), "basis": "exchange_filing", "filed_at": t.isoformat(sep=" ")}
            elif basis == "cover_letter" or (printed and not basis.startswith("fallback")):
                out[key] = {"public_on": printed, "basis": basis}
            if key in out and call:
                out[key]["call_date"] = call
            print(f"{key:48s} {out.get(key)}")
    head = ("# When each indexed document became public (point-in-time rule 4).\n"
            "# Written by scripts/fetch_document_dates.py from NSE filing lists (cached, not committed).\n"
            "# basis: exchange_filing = time of the exchange filing; cover_letter / pdf_creationDate = from the file itself.\n")
    DATES_FILE.write_text(head + yaml.safe_dump({"documents": out}, sort_keys=True), encoding="utf-8", newline="\n")
    print(f"wrote {DATES_FILE.name}: {len(out)} documents, "
          f"{sum(v['basis'] == 'exchange_filing' for v in out.values())} from exchange filings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
