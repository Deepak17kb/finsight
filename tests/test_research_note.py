"""Research-note PDF: figures from code only, the LLM summary only if verified, text escaped. SYNTHETIC data."""

from __future__ import annotations

import pymupdf

from finsight.agents.schemas import FinalAnswer
from finsight.report import note as nt


def _sections(monkeypatch):
    monkeypatch.setattr(nt, "financials_html", lambda c, s, d: nt._table(["Period", "Revenue"], [["FY2026", "1,234"]]))
    monkeypatch.setattr(nt, "price_html", lambda c, s, d: "<p>price</p>")
    monkeypatch.setattr(nt, "reaction_html", lambda c, s: "<p>reaction</p>")
    monkeypatch.setattr(nt, "governance_html", lambda c, s, d: "<p>flags</p>")
    monkeypatch.setattr(nt, "documents_html", lambda c, s, d: "<p>calls</p>")


def _text(path) -> str:
    t = " ".join(" ".join(p.get_text() for p in pymupdf.open(path)).split())       # lines wrap in a PDF
    return t.replace(chr(0xFB01), "fi").replace(chr(0xFB02), "fl")                  # and the font has ligatures


def test_note_without_summary_has_code_sections_only(conn, monkeypatch, tmp_path):
    _sections(monkeypatch)
    n = nt.build(conn, "WIPRO", summary=False, out_dir=tmp_path)
    t = _text(n.path)
    assert "Wipro (WIPRO)" in t and "1,234" in t and "Summary" not in t
    assert "Management" not in t and n.sections[-1] == "Governance red flags"     # no documents for Wipro


def test_refused_summary_is_reported_not_hidden(conn, monkeypatch, tmp_path):
    _sections(monkeypatch)
    import finsight.agents.graph as gr
    monkeypatch.setattr(gr, "ask", lambda c, q, as_of=None: FinalAnswer(
        answer_id=7, question=q, status="refused", refusal_reason="unverified", text="could not verify <b>x</b>"))
    n = nt.build(conn, "INFY", out_dir=tmp_path)
    t = _text(n.path)
    assert "did not produce a verified summary" in t and "<b>x</b>" in t        # escaped, shown as text
    assert "Checked by" not in t and "Refusal recorded as answer id 7" in t
    assert n.answer_ids == [7] and n.sections[-1].startswith("Management")
