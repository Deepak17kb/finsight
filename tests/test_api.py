"""The HTTP API (Phase 6). Agents are faked (fixed evidence, queued drafts); every figure is SYNTHETIC."""

from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from finsight.agents import graph as gr
from finsight.agents.schemas import Draft, Evidence, LLMCall, ToolCall
from finsight.api import app as api


def _ev(body: str) -> Evidence:
    return Evidence(id="", agent="quant", tool="sql", symbols=["TCS"], kind="numbers", label="SQL", text=body,
                    citation="SQL")


def _d(answer: str) -> Draft:
    return Draft(answerable=True, refusal_reason="none", answer=answer, calculations=[])


@pytest.fixture()
def client(conn, monkeypatch, tmp_path):
    """The API on the test transaction: its commits are no-ops, so the rollback after the test undoes everything."""
    monkeypatch.setattr(conn, "commit", lambda: None)
    monkeypatch.setattr(conn, "rollback", lambda: None)
    monkeypatch.setattr(api, "get_engine", lambda: SimpleNamespace(connect=lambda: contextlib.nullcontext(conn)))
    monkeypatch.setattr(api, "CACHE_DIR", tmp_path / "cache")
    return TestClient(api.app)


@pytest.fixture()
def fake_agents(monkeypatch):
    drafts: list[Draft] = []

    def sql_tool(conn, task, *a):
        return [_ev("symbol | fiscal_year | value\nTCS | 2026 | 2,670")], \
            ToolCall(agent="quant", tool="sql", input={}, ok=True, seconds=0.0), []

    def write(plan, evidence, names, problems=None):
        return drafts.pop(0), LLMCall(step="writer", provider="fake", model="w", seconds=0.0, cached=False,
                                      prompt_chars=1, reply_chars=1)
    monkeypatch.setattr(gr.quant, "sql_tool", sql_tool)
    monkeypatch.setattr(gr.quant, "ratios_tool", sql_tool)
    monkeypatch.setattr(gr.research, "research_tool", sql_tool)
    monkeypatch.setattr(gr, "write", write)
    monkeypatch.setattr("finsight.agents.planner.llm_intents", lambda q: ([], None))      # never the local LLM
    return drafts


def test_health_and_companies(client):
    h = client.get("/health").json()
    assert {k: h[k] for k in ("ok", "companies", "demo")} == {"ok": True, "companies": 26, "demo": False}
    for k in ("prices_through", "latest_filing"):                       # ISO date, or None on an empty test DB
        assert h[k] is None or (len(h[k]) == 10 and h[k][4] == "-")
    cs = client.get("/companies").json()
    assert len(cs) == 26 and sum(c["doc_coverage"] for c in cs) == 5


def test_ask_returns_the_verified_answer_and_stores_it(client, fake_agents):
    fake_agents += [_d("TCS revenue was ₹2,670 crore [Q1].")]
    r = client.post("/ask", json={"question": "What was TCS's revenue in FY2026?"})
    assert r.status_code == 200
    a = r.json()
    assert a["status"] == "answered" and "2,670" in a["text"] and a["sources"][0]["id"] == "Q1"
    rec = client.get(f"/answers/{a['answer_id']}").json()
    assert rec["final_text"] == a["text"] and rec["drafts"][0]["verdict"]["ok"]


def test_stream_sends_each_step_then_the_final_answer(client, fake_agents):
    fake_agents += [_d("TCS revenue was ₹2,699 crore [Q1]."), _d("TCS revenue was ₹2,670 crore [Q1].")]
    with client.stream("GET", "/ask/stream", params={"question": "What was TCS's revenue in FY2026?"}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    kinds = [e["event"] for e in events]
    assert kinds[0] == "plan" and kinds[-1] == "final" and kinds.count("verdict") == 2
    assert events[-1]["answer"]["status"] == "answered" and events[-1]["answer"]["answer_id"]


def test_stream_reports_an_error_instead_of_hanging(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("tool exploded")
        yield                                                                       # pragma: no cover
    monkeypatch.setattr("finsight.agents.graph.stream", boom)
    with client.stream("GET", "/ask/stream", params={"question": "What was TCS's revenue?"}) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert events == [{"event": "error", "message": "RuntimeError: tool exploded"}]


def test_bad_requests(client):
    assert client.post("/ask", json={"question": "hi"}).status_code == 422
    assert client.post("/ask", json={"question": "x" * 601}).status_code == 422
    assert client.get("/answers/987654321").status_code == 404
    assert client.get("/companies/NOSUCH").status_code == 404


def test_dashboard_is_cached_per_data_version(client, monkeypatch):
    calls = []
    monkeypatch.setattr(api.dash, "dashboard", lambda conn, s, d: calls.append(s) or {"company": {"symbol": s}})
    assert client.get("/companies/tcs").json() == {"company": {"symbol": "TCS"}}
    assert client.get("/companies/TCS").json() == {"company": {"symbol": "TCS"}}
    assert calls == ["TCS"]
    monkeypatch.setattr(api.dash, "data_stamp", lambda conn: "after the next update")
    client.get("/companies/TCS")
    assert calls == ["TCS", "TCS"]


def test_documents_serves_only_pdfs_under_data_pdfs(client, monkeypatch, tmp_path):
    root = tmp_path / "repo"
    (root / "data" / "pdfs" / "ACME").mkdir(parents=True)
    (root / "data" / "pdfs" / "ACME" / "FY2026_annual_report.pdf").write_bytes(b"%PDF-1.4 synthetic")
    (root / "data" / "pdfs" / "ACME" / "notes.txt").write_text("not a pdf")
    (root / ".env").write_text("SECRET=1")
    monkeypatch.setattr(api, "ROOT", root)
    monkeypatch.setattr(api, "PDF_ROOT", (root / "data" / "pdfs").resolve())
    ok = client.get("/documents/data/pdfs/ACME/FY2026_annual_report.pdf")
    assert ok.status_code == 200 and ok.content.startswith(b"%PDF")
    assert client.get("/documents/ACME/FY2026_annual_report.pdf").status_code == 200
    for bad in ("data/pdfs/../../.env", "data/.env", "ACME/notes.txt", "../.env", "data/pdfs/ACME/missing.pdf",
                "data/pdfs/%2e%2e/%2e%2e/.env"):
        assert client.get(f"/documents/{bad}").status_code == 404, bad


def test_evidence_page_highlights_and_stays_inside_data_pdfs(client, monkeypatch, tmp_path):
    import pymupdf

    root = tmp_path / "repo"
    (root / "data" / "pdfs" / "ACME").mkdir(parents=True)
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Revenue 1,78,650 and 2,345")
    doc.save(root / "data" / "pdfs" / "ACME" / "FY2026_annual_report.pdf")
    (root / ".env").write_text("SECRET=1")
    monkeypatch.setattr(api, "ROOT", root)
    monkeypatch.setattr(api, "PDF_ROOT", (root / "data" / "pdfs").resolve())
    ok = client.get("/evidence/page.png", params={"doc": "data/pdfs/ACME/FY2026_annual_report.pdf", "page": 1,
                                                    "values": "178650"})
    assert ok.status_code == 200 and ok.content.startswith(b"\x89PNG") and ok.headers["X-Highlights"] == "1"
    assert client.get("/evidence/page.png", params={"doc": "data/pdfs/ACME/FY2026_annual_report.pdf",
                                                    "page": 2}).status_code == 404
    for bad in ("data/pdfs/../../.env", ".env", "../.env", "data/pdfs/ACME/missing.pdf"):
        assert client.get("/evidence/page.png", params={"doc": bad, "page": 1}).status_code == 404, bad


def test_screener_and_trust(client):
    assert client.get("/screener", params={"metric": "price_to_book"}).status_code == 422
    r = client.get("/screener", params={"metric": "revenue", "as_of": "2026-12-01"})
    assert r.status_code == 200 and r.json()["as_of"] == "2026-12-01"
    t = client.get("/trust").json()
    assert {"facts", "crosscheck", "issues", "restatements"} <= set(t)
    assert all(i["kind"] in ("filing_error", "our_extraction", "classification", "regrouping", "restatement",
                             "explained") for i in t["issues"])


def test_cors_only_for_listed_origins(monkeypatch):
    """The GitHub Pages copy of the UI may call the API; no other origin gets CORS headers."""
    import importlib
    import finsight.api.app as appmod
    monkeypatch.setenv("FINSIGHT_CORS_ORIGINS", "https://deepak17kb.github.io")
    mod = importlib.reload(appmod)
    try:
        from fastapi.testclient import TestClient
        c = TestClient(mod.app)
        ok = c.options("/health", headers={"Origin": "https://deepak17kb.github.io", "Access-Control-Request-Method": "GET"})
        assert ok.headers.get("access-control-allow-origin") == "https://deepak17kb.github.io"
        bad = c.options("/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
        assert bad.headers.get("access-control-allow-origin") is None
    finally:
        monkeypatch.delenv("FINSIGHT_CORS_ORIGINS")
        importlib.reload(appmod)


def test_market_pulse_is_point_in_time(client, conn):
    """Moves come from adjusted closes on or before as_of; a later price is invisible to an earlier date."""
    from sqlalchemy import text
    conn.execute(text("INSERT INTO companies (symbol, name, segment, yf_ticker) VALUES ('ZZQ', 'Zed Test', 'Fintech', 'ZZQ.NS')"))
    rows = [("ZZQ", "2026-01-01", 100, 100), ("ZZQ", "2026-01-30", 110, 110), ("ZZQ", "2026-02-02", 99, 99),
            ("ZZQ", "2026-02-03", 120, 60), ("NIFTY_IT", "2026-02-02", 30000, 30000), ("NIFTY_IT", "2026-02-03", 30300, 30300)]
    for s, d, c, a in rows:
        conn.execute(text("INSERT INTO prices (symbol, date, close, adj_close) VALUES (:s, :d, :c, :a)"),
                     {"s": s, "d": d, "c": c, "a": a})
    m = client.get("/market", params={"as_of": "2026-02-02"}).json()
    z = next(c for c in m["companies"] if c["symbol"] == "ZZQ")
    assert z["last"] == 99 and z["date"] == "2026-02-02"
    assert z["chg"]["1D"] == -10.0 and z["chg"]["1M"] == -1.0 and z["chg"]["1Y"] is None
    assert z["spark"][-1] == 99
    z2 = next(c for c in client.get("/market", params={"as_of": "2026-02-03"}).json()["companies"] if c["symbol"] == "ZZQ")
    assert z2["last"] == 120 and z2["chg"]["1D"] == round((60 / 99 - 1) * 100, 2)   # adjusted close drives the move
    assert m["index"]["symbol"] == "NIFTY_IT" and m["index"]["chg"]["1D"] is None
    assert m["index"]["history"] == [["2026-02-02", 30000.0]]          # dated, and nothing after as_of
    assert client.get("/market/results", params={"as_of": "2026-02-02"}).status_code == 200


def test_market_race_is_rebased_and_point_in_time(client, conn):
    """Each series starts at 0% on its first close in the window; a close after as_of is never read."""
    from sqlalchemy import text
    conn.execute(text("INSERT INTO companies (symbol, name, segment, yf_ticker) VALUES ('ZZR', 'Race Test', 'Fintech', 'ZZR.NS')"))
    for d, a in [("2026-01-05", 100), ("2026-01-06", 110), ("2026-01-07", 90), ("2026-01-08", 200)]:
        conn.execute(text("INSERT INTO prices (symbol, date, close, adj_close) VALUES ('ZZR', :d, :a, :a)"), {"d": d, "a": a})
    r = client.get("/market/race", params={"as_of": "2026-01-07", "days": 30}).json()
    z = next(c for c in r["companies"] if c["symbol"] == "ZZR")
    assert r["through"] == "2026-01-07" and r["dates"][-1] == "2026-01-07"
    assert z["since"] == "2026-01-05" and z["values"] == [0.0, 10.0, -10.0]
