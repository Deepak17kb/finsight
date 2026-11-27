"""The eval-file validator. Uses a SYNTHETIC PDF and a temp CSV, never the real eval set."""

import csv
import importlib.util
from pathlib import Path

import pymupdf

spec = importlib.util.spec_from_file_location("vq", Path(__file__).resolve().parent.parent / "eval" / "validate_questions.py")
vq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vq)


def test_template_header_matches_validator():
    header = (Path(__file__).resolve().parent.parent / "eval" / "questions.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header.split(",") == vq.COLUMNS


def _csv(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=vq.COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: "" for c in vq.COLUMNS} | r)


def test_quote_page_check(tmp_path, monkeypatch):
    pdfs = tmp_path / "pdfs" / "TCS"
    pdfs.mkdir(parents=True)
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Intro page with nothing useful")
    doc.new_page().insert_text((72, 72), "Synthetic widget sales were 123 units this year")
    doc.save(pdfs / "FY2026_annual_report.pdf")
    monkeypatch.setattr(vq, "PDFS", tmp_path / "pdfs")
    base = dict(question="q?", answer="123", answer_type="number", unit="units", symbol="TCS", fiscal_period="FY2026",
                source_file="TCS/FY2026_annual_report.pdf", question_type="lookup", answerable="yes")
    _csv(tmp_path / "q.csv", [
        base | {"id": "Q001", "page": "2", "source_quote": "widget sales were 123 units"},            # ok
        base | {"id": "Q002", "page": "1", "source_quote": "widget sales were 123 units"},            # wrong page
        base | {"id": "Q003", "page": "2", "source_quote": "gadget sales were 999 units"},            # not in doc
        {"id": "Q004", "question": "not answerable?", "answer": "reference refusal text", "answer_type": "text",
         "symbol": "TCS", "fiscal_period": "FY2026", "question_type": "unanswerable", "answerable": "no",
         "refusal_reason": "future_period"},                                                      # ok
        base | {"id": "Q001", "page": "2", "source_quote": "widget sales were 123 units"},            # duplicate id
        {"id": "Q005", "question": "commentary on a no-PDF company?", "answer_type": "text", "symbol": "WIPRO",
         "fiscal_period": "FY2026", "question_type": "unanswerable", "answerable": "no",
         "refusal_reason": "no_documents"},                                                       # ok (coverage test)
        base | {"id": "Q006", "symbol": "WIPRO", "page": "2", "source_quote": "widget sales were 123 units"},  # no PDFs
        {"id": "Q007", "question": "unanswerable without a reason?", "answer_type": "text", "symbol": "TCS",
         "fiscal_period": "FY2029", "question_type": "unanswerable", "answerable": "no"},          # missing reason
    ])
    errors, warnings, n = vq.validate(tmp_path / "q.csv")
    assert n == 8
    assert any("Q002" in e and "found on page(s) [2]" in e for e in errors)
    assert any("Q003" in e and "not found anywhere" in e for e in errors)
    assert any("duplicate id" in e for e in errors)
    assert any("Q006" in e and "have no PDFs" in e for e in errors)
    assert any("Q007" in e and "refusal_reason" in e for e in errors)
    assert not any(e.startswith(("Q004", "Q005")) for e in errors)
    assert not warnings                          # a reference refusal text in 'answer' is allowed
    assert len(errors) == 5


def test_symbol_sets_follow_companies_yaml():
    assert len(vq.ALL_SYMBOLS) == 26
    assert vq.SYMBOLS == {"TCS", "INFY", "HCLTECH", "PERSISTENT", "PAYTM"}
