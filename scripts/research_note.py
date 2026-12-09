"""Write a research-note PDF for one company (Phase 5 feature) to data/notes/<SYMBOL>_<date>.pdf.

Usage:
    .venv\Scripts\python.exe scripts\research_note.py INFY
    .venv\Scripts\python.exe scripts\research_note.py WIPRO --as-of 2026-06-30 --no-summary
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.db import get_engine  # noqa: E402
from finsight.report.note import build  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol")
    ap.add_argument("--as-of", type=date.fromisoformat)
    ap.add_argument("--no-summary", action="store_true", help="skip the LLM summary (figures and engines only)")
    a = ap.parse_args()
    with get_engine().connect() as conn:
        note = build(conn, a.symbol.upper(), as_of=a.as_of, summary=not a.no_summary)
        conn.commit()
    print(f"wrote {note.path.relative_to(ROOT)} (sections: {', '.join(note.sections)}; summary answer ids: {note.answer_ids})")


if __name__ == "__main__":
    main()
