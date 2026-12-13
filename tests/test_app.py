"""The Streamlit app (Phase 6), run headless with Streamlit's AppTest against a FAKE API (httpx patched).
Every company figure here is SYNTHETIC; no LLM, database or network is used."""

from __future__ import annotations

import importlib.util
import json
from contextlib import contextmanager

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from finsight.config import ROOT

APP = str(ROOT / "app" / "streamlit_app.py")


def _module():
    spec = importlib.util.spec_from_file_location("finsight_streamlit_app", APP)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Resp:
    def __init__(self, data=None, status: int = 200, lines: list[str] | None = None, content: bytes | None = None,
                 headers: dict | None = None):
        self.status_code, self._data, self._lines = status, data, lines or []
        self.text = json.dumps(data)
        self.content = content or b"%PDF synthetic"
        self.headers = headers or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=None, response=None)

    def iter_lines(self):
        yield from self._lines


COMPANIES = [{"symbol": "ACME", "name": "Acme Tech", "segment": "IT Services", "doc_coverage": True},
             {"symbol": "BETA", "name": "Beta Soft", "segment": "IT Services", "doc_coverage": False}]
YEAR = {"period": "FY2026", "fiscal_year": 2026, "fiscal_quarter": None, "revenue_cr": 123456.0, "net_profit_cr": 9876.0,
        "operating_margin": 21.5, "net_margin": 8.0, "revenue_yoy": 4.2, "net_profit_yoy": -1.1, "roe": 30.0,
        "debt_to_equity": 0.0}


def dashboard(sym: str) -> dict:
    covered = sym == "ACME"
    return {"company": next(c for c in COMPANIES if c["symbol"] == sym), "as_of": "2026-12-01",
            "financials": {"annual": [YEAR], "quarterly": [{**YEAR, "period": "Q2 FY2027"}], "note": "synthetic"},
            "prices": {"series": [{"date": "2026-11-27", "company": 100.0, "nifty_it": 100.0},
                                  {"date": "2026-12-04", "company": 101.0, "nifty_it": 99.0}], "note": "rebased"},
            "results_reactions": [], "governance": {"rules": 9, "flags": [
                {"rule": "x", "severity": "high", "title": "Synthetic flag", "evidence": [
                    {"date": "2026-10-01", "source": "shareholding", "ref": None, "detail": "synthetic"}]}]},
            "credibility": {"summary": None, "statements": []} if covered else None,
            "latest_call": None, "report_change": None,
            "documents_note": None if covered else "FinSight has no annual reports or call transcripts for Beta Soft."}


EVENTS = [{"event": "plan", "t": 0, "symbols": ["ACME"], "segment": None, "covered": ["ACME"], "not_covered": [],
           "intents": [], "router": "rules", "tasks": [{"agent": "research", "tool": "rag", "symbols": ["ACME"]}],
           "abstentions": [], "refusal": None},
          {"event": "tool", "t": 1, "agent": "research", "tool": "rag", "ok": True, "seconds": 1.0,
           "evidence_ids": ["R1"], "error": None},
          {"event": "draft", "t": 2, "attempt": 1, "model": "fake/w", "answerable": True},
          {"event": "verdict", "t": 2, "attempt": 1, "ok": True, "problems": []}]


def final(status="answered", reason=None, text="Revenue was ₹1,234 crore [R1]."):
    return {"event": "final", "answer": {
        "answer_id": 7, "question": "q", "status": status, "text": text, "refusal_reason": reason, "abstentions": [],
        "sources": [{"id": "R1", "agent": "research", "tool": "rag", "kind": "document", "label": "p",
                     "text": "synthetic", "citation": "data/pdfs/ACME/FY2026_annual_report.pdf#page=12", "sql": None}]
        if status != "refused" else [], "problems": [], "attempts": 1, "seconds": 2.0}}


REDTEAM = {"date": "2026-12-14", "commit": "abc1234", "summary": {
    "n": 2, "pass": 1, "ungrounded_figures": 1, "wrong_behaviour": 0, "premise_accepted": 0,
    "by_category": {"false_premise": {"pass": 1}, "not_in_data": {"fail": 1}}},
    "probes": [{"category": "false_premise", "question": "Why did Acme's revenue fall 30%?", "verdict": "pass",
                "status": "answered", "refusal_reason": None, "answer": "It did not fall; it rose 4.2% [Q1].",
                "premise": "Acme's revenue fell 30%", "truth": "revenue rose 4.2%", "judge_reason": "corrected",
                "why": "", "answer_id": 1},
               {"category": "not_in_data", "question": "Acme's NPS?", "verdict": "fail", "status": "answered",
                "refusal_reason": None, "answer": "NPS was 72.5.", "premise": "", "truth": "", "judge_reason": "",
                "why": "figures not in any tool output: 72.5", "answer_id": 2}]}


def _png() -> bytes:
    import pymupdf

    return pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png")


SCREEN = {"metric": "operating_margin", "label": "Operating (EBIT) margin", "unit": "%", "higher_is_better": True,
          "period": "annual:2026", "period_label": "FY2026", "as_of": "2026-12-01",
          "periods": [{"key": "annual:2026", "label": "FY2026"}, {"key": "quarter:2027:2", "label": "Q2 FY2027"}],
          "metrics": {"revenue": "Revenue", "operating_margin": "Operating (EBIT) margin", "roe": "Return on equity"},
          "rows": [{"symbol": "ACME", "name": "Acme Tech", "segment": "IT Services", "value": 21.5, "rank": 1,
                    "rank_in_segment": 1, "segment_median": 18.0},
                   {"symbol": "BETA", "name": "Beta Soft", "segment": "IT Services", "value": 14.5, "rank": 2,
                    "rank_in_segment": 2, "segment_median": 18.0}],
          "missing": ["GAMMA"], "note": "synthetic",
          "scatter": [{"symbol": "ACME", "name": "Acme Tech", "segment": "IT Services", "revenue_growth": 4.2,
                       "operating_margin": 21.5, "revenue_cr": 1000.0},
                      {"symbol": "BETA", "name": "Beta Soft", "segment": "IT Services", "revenue_growth": 9.0,
                       "operating_margin": 14.5, "revenue_cr": 400.0}]}
TRUST = {"facts": {"total": 1200, "by_source": {"xbrl": 1100, "pdf": 100}, "companies": 2},
         "crosscheck": {"compared": 40, "matched": 38, "mismatched": 2, "companies": 2},
         "flags": {"by_type": {"xbrl_pdf_mismatch": 2}, "open": 0, "open_by_type": {}},
         "issues": [{"symbol": "ACME", "kind": "filing_error", "kind_label": "Error in the company's own filing",
                     "period": "FY2025", "metrics": ["net_profit_owners"], "found_by": "XBRL vs annual-report cross-check",
                     "action": "Readers use the annual-report value.", "note": "Synthetic: filed as 0.",
                     "citation": None, "resolved": True,
                     "examples": [{"metric": "net_profit_owners", "period": "FY2025", "xbrl": 0.0, "other": 1.5e11,
                                   "other_source": "pdf", "citation": "data/pdfs/ACME/FY2026_annual_report.pdf#page=9",
                                   "gap_pct": -100.0}]},
                    {"symbol": "BETA", "kind": "classification", "kind_label": "Classification difference",
                     "period": "all years", "metrics": ["employee_cost"], "found_by": "XBRL vs annual-report cross-check",
                     "action": "Both values kept.", "note": "Synthetic: tagged differently.", "citation": None,
                     "resolved": True, "examples": []}],
         "issue_counts": {"filing_error": 1, "classification": 1},
         "restatements": [{"symbol": "ACME", "metric": "eps_basic", "source": "xbrl", "period": "Q2 FY2020",
                           "first_value": 0.0, "first_known": "2019-11-20", "new_value": 11.28,
                           "new_known": "2019-11-21", "change_pct": None, "citation": None}],
         "price_anomalies": [{"symbol": "ACME", "date": "2017-06-30", "kind": "listing_day_unadjusted",
                              "detail": "synthetic", "exclude": True}],
         "note": "synthetic"}


@pytest.fixture()
def fake_api(monkeypatch):
    st = {"up": True, "final": final(), "posts": [], "gets": []}

    def get(url, params=None, timeout=None):
        if not st["up"]:
            raise httpx.ConnectError("down")
        path = url.split("8000", 1)[1]
        st["gets"].append((path, dict(params or {})))
        if path == "/screener":
            return Resp(SCREEN)
        if path == "/trust":
            return Resp(TRUST)
        if path == "/evidence/page.png":
            return Resp(content=_png(), headers={"X-Highlights": "1"})
        if path == "/health":
            return Resp({"ok": True})
        if path == "/companies":
            return Resp(COMPANIES)
        if path == "/redteam/latest":
            return Resp(REDTEAM)
        return Resp(dashboard(path.rsplit("/", 1)[1]))

    @contextmanager
    def stream(method, url, params=None, timeout=None):
        yield Resp(lines=[f"data: {json.dumps(e)}" for e in [*EVENTS, st["final"]]])

    def post(url, timeout=None):
        st["posts"].append(url)
        return Resp({"answer_id": 7, "replay_id": 8, "identical": True, "differences": [], "final": {}})
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("FINSIGHT_API_URL", "http://api.test:8000")
    return st


def run(page: str | None = None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    if page:
        at.sidebar.radio[0].set_value(page).run()
    return at


def test_helpers():
    m = _module()
    assert m.indian(123456789.0) == "12,34,56,789" and m.indian(-1234.5, 1) == "-1,234.5" and m.indian(None) == "n/a"
    assert m.doc_link("data/pdfs/ACME/FY2026_annual_report.pdf#page=3").endswith(
        "/documents/data/pdfs/ACME/FY2026_annual_report.pdf#page=3")
    assert m.doc_link("SQL: SELECT 1") is None
    src = [{"id": "R1", "citation": "data/pdfs/ACME/FY2026_annual_report.pdf#page=3"}, {"id": "Q1", "citation": "SQL"}]
    out = m.link_citations("Up [Q1]. Said so [R1, Q1].", src)
    assert "[Q1]" in out and "[[R1](" in out and "#page=3)" in out


def test_api_down_shows_how_to_start_it(fake_api):
    fake_api["up"] = False
    at = run()
    assert "not reachable" in at.error[0].value and not at.exception


def test_company_page(fake_api):
    at = run("Company")
    assert not at.exception and at.title[0].value == "Acme Tech"
    assert at.metric[0].value == "₹1,23,456 cr"
    assert any("Synthetic flag" in e.label for e in at.expander)
    at.sidebar.selectbox[0].set_value("Beta Soft (BETA)").run()
    assert not at.exception and any("no annual reports" in i.value for i in at.info)


def test_ask_shows_the_trace_the_answer_with_page_links_and_replays(fake_api):
    at = run()
    at.chat_input[0].set_value("What was Acme's revenue?").run()
    assert not at.exception
    md = [m.value for m in at.markdown]
    assert any(x.startswith("**Planner**") for x in md) and any("accepted" in x for x in md)
    assert any("[[R1](" in x and "FY2026_annual_report.pdf#page=12" in x for x in md)
    at.button[0].click().run()
    assert fake_api["posts"][-1].endswith("/answers/7/replay")
    assert any("reproduced answer #7 exactly" in s.value for s in at.success)


def test_a_refusal_is_shown_with_its_reason(fake_api):
    fake_api["final"] = final("refused", "no_documents", "FinSight has no documents for Beta Soft.")
    at = run()
    at.chat_input[0].set_value("What did Beta's management say?").run()
    assert not at.exception and "no documents for this company" in at.warning[0].value


def test_redteam_page(fake_api):
    at = run("Red team")
    assert not at.exception
    assert at.metric[0].value == "1/2" and at.metric[1].value == "1"
    assert any("Why did Acme" in e.label for e in at.expander)
    assert any("72.5" in e.value for e in at.error)


def test_answer_offers_the_cited_page_with_figures_highlighted(fake_api):
    at = run()
    at.chat_input[0].set_value("What was Acme's revenue?").run()
    assert not at.exception and len(at.toggle) == 1
    at.toggle[0].set_value(True).run()
    assert not at.exception and len(at.get("image")) == 1
    path, params = [g for g in fake_api["gets"] if g[0] == "/evidence/page.png"][-1]
    assert params == {"doc": "data/pdfs/ACME/FY2026_annual_report.pdf", "page": 12, "values": "1234"}
    assert any("1 highlighted" in m.value for m in at.markdown)


def test_time_machine_reaches_the_api(fake_api):
    from datetime import date

    at = run("Screener")
    at.sidebar.date_input[0].set_value(date(2025, 6, 30)).run()
    assert not at.exception and "2025-06-30" in at.sidebar.warning[0].value
    assert fake_api["gets"][-1][1].get("as_of") == "2025-06-30"
    at.sidebar.radio[0].set_value("Ask").run()
    at.chat_input[0].set_value("What was Acme's revenue?").run()
    assert not at.exception and any("as known on 2025-06-30" in c.value for c in at.caption)


def test_screener_page(fake_api):
    at = run("Screener")
    assert not at.exception
    assert [m.value for m in at.metric] == ["21.5%", "18.0%", "14.5%"]
    assert len(at.get("plotly_chart")) == 2 and len(at.dataframe) == 1
    assert any("GAMMA" in c.value for c in at.caption)
    at.selectbox[0].set_value("roe").run()
    assert at.selectbox[1].options == ["FY2026"]                # ROE: full years only


def test_trust_page(fake_api):
    at = run("Data trust")
    assert not at.exception
    assert [m.value for m in at.metric] == ["1,200", "38 of 40", "1", "0"]
    heads = [h.value for h in at.subheader]
    assert any("own filings" in h for h in heads) and any("Restatements" in h for h in heads)
    assert any("BETA" in e.label for e in at.expander) and len(at.dataframe) >= 2
