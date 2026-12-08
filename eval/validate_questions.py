"""Validate eval/questions.csv (format + every answer's quote really is on the cited page).

It checks the file Deepak writes and never edits it or suggests answers.
Usage:  .venv\\Scripts\\python.exe eval\\validate_questions.py [path/to/questions.csv]
Exit code 0 = no errors (warnings allowed).
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
PDFS = ROOT / "data" / "pdfs"
COLUMNS = ["id", "question", "answer", "also_accepted", "answer_type", "unit", "symbol", "fiscal_period", "source_file", "page",
           "source_quote", "question_type", "answerable", "refusal_reason", "notes"]
ANSWER_TYPES = {"number", "text", "list", "yes_no"}
QUESTION_TYPES = {"lookup", "calculation", "comparison", "trend", "management_commentary", "unanswerable"}
# Why FinSight must refuse an unanswerable question (the eval checks the reason, not just the refusal).
REFUSAL_REASONS = {
    "future_period",   # asks about a period that has not happened yet
    "no_documents",    # company has no PDFs, so no commentary/document answers (CLAUDE.md section 4)
    "not_in_data",     # period/figure outside the data FinSight holds
    "speculative",     # forecast, ranking of future returns, investment advice
}
PERIOD = re.compile(r"^FY20\d{2}(Q[1-4])?$")


def _universe() -> tuple[set[str], set[str]]:
    """(all 26 symbols, the doc-coverage symbols) from config/companies.yaml (CLAUDE.md §4 coverage tiers)."""
    import yaml

    cos = yaml.safe_load((ROOT / "config" / "companies.yaml").read_text(encoding="utf-8"))["companies"]
    return {c["symbol"] for c in cos}, {c["symbol"] for c in cos if c.get("doc_coverage")}


ALL_SYMBOLS, SYMBOLS = _universe()


def _norm(s: str) -> str:
    """Compare text the way it reads: case, whitespace, quotes and dashes normalised."""
    s = s.lower().translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "}))
    return re.sub(r"\s+", " ", s).strip()


def _page_texts(page: pymupdf.Page) -> list[str]:
    """The page's text with the PDF's own spaces, and as most PDF viewers copy it (spaces guessed
    from gaps). A quote may have been copied from either, so it may match either."""
    own = page.get_text(flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_INHIBIT_SPACES)
    return [_norm(own), _norm(page.get_text())]


def validate(path: Path) -> tuple[list[str], list[str], int]:
    errors, warnings = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != COLUMNS:
            return [f"header must be exactly: {','.join(COLUMNS)}  (got {reader.fieldnames})"], [], 0
        rows = list(reader)
    docs: dict[str, pymupdf.Document] = {}
    seen: set[str] = set()
    for n, r in enumerate(rows, start=2):
        rid = (r["id"] or "").strip() or f"line {n}"
        err = lambda m: errors.append(f"{rid}: {m}")    # noqa: E731
        if rid in seen:
            err("duplicate id")
        seen.add(rid)
        if not r["question"].strip():
            err("question is empty")
        if r["answer_type"] not in ANSWER_TYPES:
            err(f"answer_type '{r['answer_type']}' not in {sorted(ANSWER_TYPES)}")
        if r["question_type"] not in QUESTION_TYPES:
            err(f"question_type '{r['question_type']}' not in {sorted(QUESTION_TYPES)}")
        syms = [s.strip() for s in r["symbol"].split(";") if s.strip()]
        if not syms or any(s not in ALL_SYMBOLS for s in syms):
            err(f"symbol '{r['symbol']}' must be one or more of the 26 symbols in config/companies.yaml, separated by ';'")
        if not PERIOD.match(r["fiscal_period"].strip()):
            err(f"fiscal_period '{r['fiscal_period']}' must look like FY2026 or FY2026Q2")
        answerable = r["answerable"].strip().lower()
        if answerable not in ("yes", "no"):
            err("answerable must be yes or no")
            continue
        no_docs = [s for s in syms if s in ALL_SYMBOLS and s not in SYMBOLS]
        from_db = r["source_file"].strip().lower() == "database"     # answered from the fact database (XBRL), any company
        if answerable == "yes" and no_docs and not from_db:
            err(f"{no_docs} have no PDFs, so an answerable row cannot cite a page for them. Use one of "
                f"{sorted(SYMBOLS)}, or make it an unanswerable row (tests that FinSight refuses to guess)")
        if answerable == "no":
            if r["question_type"] != "unanswerable":
                warnings.append(f"{rid}: answerable=no but question_type is '{r['question_type']}' (expected 'unanswerable')")
            if r["refusal_reason"].strip() not in REFUSAL_REASONS:
                err(f"refusal_reason '{r['refusal_reason']}' must be one of {sorted(REFUSAL_REASONS)} for an unanswerable row")
            # 'answer' may hold a reference refusal text (optional) for unanswerable rows
            continue
        if r["refusal_reason"].strip():
            warnings.append(f"{rid}: refusal_reason is set but the row is answerable (it will be ignored)")
        if not r["answer"].strip():
            err("answer is empty")
        if r["answer_type"] == "number" and not r["unit"].strip():
            warnings.append(f"{rid}: number answer without a unit")
        if from_db:
            if not r["notes"].strip():
                err("a 'database' answer needs notes saying which figures it uses")
            continue
        src = r["source_file"].strip().replace("\\", "/")
        pdf = PDFS / src
        if not src or not pdf.exists():
            err(f"source_file '{src}' not found under data/pdfs/")
            continue
        try:
            page = int(r["page"])
        except ValueError:
            err(f"page '{r['page']}' is not a whole number")
            continue
        doc = docs.setdefault(src, pymupdf.open(pdf))
        if not 1 <= page <= doc.page_count:
            err(f"page {page} outside 1..{doc.page_count}")
            continue
        quote = _norm(r["source_quote"])
        if len(quote.split()) < 3:
            err("source_quote must be a phrase of at least 3 words copied from the page")
            continue
        if not any(quote in t for t in _page_texts(doc[page - 1])):
            found = [i + 1 for i in range(doc.page_count) if any(quote in t for t in _page_texts(doc[i]))]
            if found:
                err(f"source_quote not on page {page}, but found on page(s) {found[:5]} "
                    "(use the PDF viewer's page number, not the printed one)")
            else:
                err(f"source_quote not found anywhere in {src} (copy-paste it from the PDF; check for typos)")
    return errors, warnings, len(rows)


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "questions.csv"
    errors, warnings, n = validate(path)
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print(f"\n{n} question(s): {len(errors)} error(s), {len(warnings)} warning(s)")
    if n == 0:
        print("questions.csv has only the header so far.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
