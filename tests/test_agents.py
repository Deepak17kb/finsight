"""Phase 5 agents: planner, verifier, graph loop, audit trail and replay, quant tool and login role.

No network and no LLM: tools and the Writer are replaced by fakes. All figures are SYNTHETIC test fixtures.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from finsight.agents import graph as gr
from finsight.agents import planner as pl
from finsight.agents import quant as qa
from finsight.agents.schemas import Draft, Evidence, LLMCall, Task, ToolCall
from finsight.agents.verifier import sentences, verify
from finsight.audit import trail
from finsight.quant.sql import SQLResult, UnsafeSQL
from finsight.rag.answer import Calculation

NO_DOCS = {"WIPRO", "MPHASIS", "COFORGE"}


# ------------------------------------------------------------------------------------------------ planner --
@pytest.mark.parametrize("q, want", [
    ("How did Infosys's margins change?", ["INFY"]),
    ("Compare TCS and Tata Consultancy Services", ["TCS"]),
    ("HCLTech vs HCL Technologies vs Wipro", ["HCLTECH", "WIPRO"]),
    ("What is One 97 Communications' loss?", ["PAYTM"]),
    ("LTIMindtree revenue", ["LTM"]),
    ("LTM's revenue in FY2026", ["LTM"]),
    ("Persistent's trailing twelve-month (LTM) attrition", ["PERSISTENT"]),   # LTM = last twelve months here
    ("LTM attrition at Infosys", ["INFY"]),
    ("BSE Ltd net profit", ["BSE"]),
    ("Is TCS listed on BSE?", ["TCS"]),                                      # the exchange, not BSE Ltd
    ("BSE's revenue in FY2025", ["BSE"]),
    ("L&T Technology Services and KPIT", ["KPITTECH", "LTTS"]),
    ("PolicyBazaar and KFin", ["KFINTECH", "POLICYBZR"]),
    ("What did management say about AI?", []),
])
def test_company_aliases(q, want):
    assert pl.detect_companies(q) == want


def test_segments_and_intents():
    assert pl.detect_segment("Which fintech company had the highest profit?") == "Fintech"
    assert pl.detect_segment("Rank all companies by revenue") == "all"
    assert pl.detect_segment("Which IT services firm grew fastest?") == "IT Services"
    assert "ratios" in pl.detect_intents("How did Wipro's revenue change in FY2026?")          # change + a metric
    assert "ratios" not in pl.detect_intents("What changed in Persistent's annual report?")    # no metric named
    assert "report_change" in pl.detect_intents("What changed in Persistent's annual report?")
    assert "documents" in pl.detect_intents("What did TCS management say about attrition?")
    assert "documents" not in pl.detect_intents("What was TCS's revenue in FY2026?")
    assert pl.fiscal_years("FY2026 vs FY25 and FY 2024") == [2026, 2025, 2024]


def test_words_inside_a_company_name_are_not_cues():
    """Red-team run 2026-12-14: "Computer Age Management Services" read as a management-commentary question, so a
    future-period question about CAMS got a no_documents reason instead of future_period."""
    assert "documents" not in pl.detect_intents("What will Computer Age Management Services's revenue be in FY2029?")
    assert "documents" in pl.detect_intents("What did Computer Age Management Services's management say?")
    assert pl.detect_companies("What will Computer Age Management Services's revenue be in FY2029?") == ["CAMS"]


def test_commentary_on_company_without_documents_is_refused_by_code(conn):
    p, rep = pl.plan(conn, "What did Wipro's management say about deal wins?", use_llm=False)
    assert rep is None and p.refusal is not None and p.refusal.reason == "no_documents"
    assert "Wipro" in p.refusal.text and not p.tasks


def test_numeric_part_is_still_planned_and_other_company_abstains(conn):
    p, _ = pl.plan(conn, "How did TCS and Wipro revenue change in FY2026, and what did management say about demand?",
                   use_llm=False)
    assert p.covered == ["TCS"] and p.not_covered == ["WIPRO"] and p.refusal is None
    tools = {(t.agent, t.tool): t.symbols for t in p.tasks}
    assert tools[("quant", "sql")] == ["TCS", "WIPRO"] and ("quant", "ratios") in tools
    assert tools[("research", "rag")] == ["TCS"]                      # Wipro never reaches retrieval
    assert [a.symbols for a in p.abstentions] == [["WIPRO"]] and p.abstentions[0].reason == "no_documents"


def test_document_engines_only_for_covered_companies(conn):
    p, _ = pl.plan(conn, "How credible is the guidance of Infosys and Coforge?", use_llm=False)
    eng = [t for t in p.tasks if t.tool == "credibility"]
    assert len(eng) == 1 and eng[0].symbols == ["INFY"]
    assert [a.symbols for a in p.abstentions] == [["COFORGE"]]


def test_speculative_and_future_questions_are_refused_before_any_tool(conn, monkeypatch):
    p, _ = pl.plan(conn, "Should I buy Infosys shares?", use_llm=False)
    assert p.refusal.reason == "speculative" and not p.tasks
    monkeypatch.setattr(pl, "latest_reported_year", lambda c, s, d: 2027)
    p, _ = pl.plan(conn, "What will TCS's revenue be in FY2029?", use_llm=False)
    assert p.refusal.reason == "future_period"
    p, _ = pl.plan(conn, "What revenue growth did TCS guide for FY2029?", use_llm=False)   # guidance is answerable
    assert p.refusal is None


def test_as_of_uses_point_in_time_tools_not_todays_views(conn):
    p, _ = pl.plan(conn, "What was Infosys's net profit in FY2025?", as_of=date(2025, 6, 30), use_llm=False)
    assert [(t.agent, t.tool) for t in p.tasks] == [("quant", "ratios"), ("research", "rag")]   # no SQL on today's views


def test_llm_router_only_when_no_cue(conn, monkeypatch):
    called = []
    monkeypatch.setattr(pl, "llm_intents", lambda q: (called.append(q), (["financials"], None))[1])
    pl.plan(conn, "What was TCS's revenue in FY2026?")
    assert not called
    p, _ = pl.plan(conn, "Tell me about Coforge")
    assert called and p.router == "rules+llm" and p.intents == ["financials"]          # no documents for Coforge
    monkeypatch.setattr(pl, "llm_intents", lambda q: (["red_flags", "ratios"], None))
    p, _ = pl.plan(conn, "Tell me about Infosys")
    assert p.intents == ["ratios", "documents"]         # engines only from explicit cues; documents for covered


def test_figure_questions_about_covered_companies_also_search_documents(conn):
    p, _ = pl.plan(conn, "What was TCS's revenue in FY2026?", use_llm=False)
    assert [(t.agent, t.tool) for t in p.tasks] == [("quant", "sql"), ("research", "rag")] and not p.abstentions
    p, _ = pl.plan(conn, "What was Wipro's revenue in FY2026?", use_llm=False)
    assert [(t.agent, t.tool) for t in p.tasks] == [("quant", "sql")] and not p.abstentions


# ----------------------------------------------------------------------------------------------- verifier --
def _ev(i, kind, body, symbols=("TCS",), tool="sql", agent=None) -> Evidence:
    agent = agent or {"Q": "quant", "R": "research", "M": "model"}.get(i[:1], "research" if tool == "rag" else "quant")
    return Evidence(id=i, agent=agent, tool=tool, symbols=list(symbols), kind=kind, label=i, text=body, citation=i)


EV = [_ev("Q1", "numbers", "symbol | fiscal_year | value\nTCS | 2026 | 2,670\nTCS | 2025 | 2,553"),
      _ev("R1", "document", "Our margin was 24.5% and we expect demand to improve.", tool="rag"),
      _ev("Q2", "numbers", "WIPRO | 2026 | 912", symbols=("WIPRO",))]


def _d(text, calcs=()) -> Draft:
    return Draft(answerable=True, refusal_reason="none", answer=text, calculations=list(calcs))


def test_sentences_keep_citations_and_decimals():
    s = sentences("Revenue was ₹2,670 crore [Q1]. Margin was 24.5% [R1, Q1]. Done")
    assert s == ["Revenue was ₹2,670 crore [Q1].", "Margin was 24.5% [R1, Q1].", "Done"]


def test_figures_must_come_from_the_evidence_each_sentence_cites():
    assert verify(_d("Revenue was ₹2,670 crore in FY2026 [Q1]."), EV, question="q", no_docs=NO_DOCS).ok
    v = verify(_d("Revenue was ₹2,699 crore [Q1]."), EV, question="q", no_docs=NO_DOCS)
    assert not v.ok and any("2699" in p for p in v.problems)
    v = verify(_d("The margin was 24.5% [Q1]."), EV, question="q", no_docs=NO_DOCS)   # true, but not in Q1
    assert not v.ok
    v = verify(_d("Revenue was ₹2,670 crore. It was reported [Q1]."), EV, question="q", no_docs=NO_DOCS)
    assert any("cites no evidence" in p for p in v.problems)
    assert not verify(_d("Revenue grew [Q9]."), EV, question="q", no_docs=NO_DOCS).ok
    assert not verify(_d("Revenue grew."), EV, question="q", no_docs=NO_DOCS).ok          # nothing cited at all


def test_question_figures_may_be_echoed():
    v = verify(_d("Revenue of ₹2,670 crore was above ₹2,000 crore [Q1]."), EV, question="Was it above ₹2,000 crore?",
               no_docs=NO_DOCS)
    assert v.ok


def test_calculations_are_done_by_code():
    c = Calculation(name="c1", op="percent_change", a="2,670", b="2,553")
    v = verify(_d("Revenue rose {c1} [Q1].", [c]), EV, question="q", no_docs=NO_DOCS)
    assert v.ok and "4.58%" in v.text
    bad = Calculation(name="c1", op="percent_change", a="2,670", b="1,000")
    assert not verify(_d("Revenue rose {c1} [Q1].", [bad]), EV, question="q", no_docs=NO_DOCS).ok


def test_commentary_needs_a_document_and_a_covered_company():
    assert verify(_d("Management expects demand to improve [R1]."), EV, question="q", no_docs=NO_DOCS).ok
    v = verify(_d("Management expects demand to improve [Q1]."), EV, question="q", no_docs=NO_DOCS)
    assert any("cites no document" in p for p in v.problems)
    v = verify(_d("Wipro's management expects demand to improve [R1]."), EV, question="q", no_docs=NO_DOCS)
    assert any("WIPRO" in p for p in v.problems)
    assert verify(_d("Wipro's revenue was 912 crore in FY2026 [Q2]."), EV, question="q", no_docs=NO_DOCS).ok
    ok = verify(_d("Wipro's revenue was 912 crore [Q2]. FinSight has no transcripts for Wipro, so it cannot report "
                   "what management said."), EV, question="q", no_docs=NO_DOCS)
    assert ok.ok


# ------------------------------------------------------------------------------------------- graph loop --
@pytest.fixture()
def fakes(monkeypatch):
    """Tools return fixed evidence; the Writer returns queued drafts."""
    st = {"drafts": [], "prompts": []}

    def tool(agent, evs):
        def f(conn, task, *a):
            return ([e.model_copy() for e in evs],
                    ToolCall(agent=agent, tool=task.tool, input={}, ok=True, seconds=0.0), [])
        return f
    monkeypatch.setattr(gr.quant, "sql_tool", tool("quant", [_ev("", "numbers", "TCS | 2026 | 2,670\nWIPRO | 2026 | 912")]))
    monkeypatch.setattr(gr.quant, "ratios_tool", tool("quant", [_ev("", "numbers", "TCS | FY2026 | 24.53%")]))
    monkeypatch.setattr(gr.research, "research_tool",
                        tool("research", [_ev("", "document", "We expect demand to improve.", tool="rag")]))

    def write(plan, evidence, names, problems=None):
        st["prompts"].append(problems)
        d = st["drafts"].pop(0)
        return d, LLMCall(step="writer", provider="fake", model="w", seconds=0.0, cached=False, prompt_chars=1, reply_chars=1)
    monkeypatch.setattr(gr, "write", write)
    return st


Q_MIXED = "How did TCS and Wipro revenue change in FY2026, and what did management say about demand?"


def test_rejected_draft_goes_back_with_problems_then_passes(conn, fakes):
    fakes["drafts"] = [_d("TCS revenue was ₹2,699 crore [Q1]."),
                       _d("TCS revenue was ₹2,670 crore [Q1] and management expects demand to improve [R1].")]
    st = gr.run(conn, "What was TCS's revenue in FY2026 and what did management say?", use_llm_router=False)
    f = st["final"]
    assert f.status == "answered" and f.attempts == 2 and "2699" in " ".join(f.problems)
    assert fakes["prompts"][0] is None and fakes["prompts"][1]          # the second call saw the problems
    assert {e.id for e in f.sources} == {"Q1", "R1"}


def test_unverifiable_answer_abstains_after_retries(conn, fakes):
    fakes["drafts"] = [_d("TCS revenue was ₹9,999 crore [Q1].")] * (gr.MAX_RETRIES + 1)
    f = gr.run(conn, "What was TCS's revenue in FY2026?", use_llm_router=False)["final"]
    assert f.status == "refused" and f.refusal_reason == "unverified" and f.attempts == gr.MAX_RETRIES + 1
    assert "9,999" not in f.text


def test_partial_answer_carries_the_coverage_note_from_code(conn, fakes):
    fakes["drafts"] = [_d("TCS revenue was ₹2,670 crore and Wipro's was 912 crore in FY2026 [Q1]. "
                          "FinSight has no transcripts for Wipro. Management expects demand to improve [R1].")]
    f = gr.run(conn, Q_MIXED, use_llm_router=False)["final"]
    assert f.status == "partial" and f.abstentions[0].symbols == ["WIPRO"]
    assert f.text.count("no annual reports or call transcripts") == 1        # the Writer's own version is dropped
    assert "FinSight has no transcripts for Wipro." not in f.text


def test_refusals_without_writer(conn, fakes):
    f = gr.run(conn, "What did Wipro's management say about deal wins?", use_llm_router=False)["final"]
    assert f.status == "refused" and f.refusal_reason == "no_documents" and f.attempts == 0


def test_call_diff_routing(conn):
    q = "What changed in Infosys's earnings call compared with the previous quarter?"
    assert "call_diff" in pl.detect_intents(q)
    p, _ = pl.plan(conn, q, use_llm=False)
    assert ("model", "call_diff") in [(t.agent, t.tool) for t in p.tasks]
    p, _ = pl.plan(conn, "What changed on Wipro's call versus the last call?", use_llm=False)
    assert p.refusal is not None and p.refusal.reason == "no_documents"           # built from transcripts


def test_call_diff_guidance_changes(conn):
    from finsight.analysis.call_diff import guidance_changes

    conn.execute(text("""INSERT INTO documents (doc_id, symbol, doc_type, fiscal_year, fiscal_quarter, path, sha256,
                         chunker_version, is_current, known_at, n_pages, known_at_basis)
                         VALUES (-1, 'INFY', 'concall_transcript', 2027, 1, 'x1.pdf', 'a', 3, true, '2026-07-20', 1, 't'),
                                (-2, 'INFY', 'concall_transcript', 2027, 2, 'x2.pdf', 'b', 3, true, '2026-10-20', 1, 't')"""))
    conn.execute(text("""INSERT INTO guidance_items (doc_id, symbol, kind, metric, basis, target_fy, low, high, page, quote,
                         known_at, extractor) VALUES
        (-1, 'INFY', 'guidance', 'revenue_growth_cc', 'reported', 2027, 1.5, 3, 5, 'q1 quote', '2026-07-20', 't'),
        (-2, 'INFY', 'guidance', 'revenue_growth_cc', 'reported', 2027, 1, 2, 3, 'q2 quote', '2026-10-20', 't'),
        (-2, 'INFY', 'guidance', 'operating_margin', 'reported', 2027, 20, 22, 3, 'margin', '2026-10-20', 't')"""))
    got = {g["metric"]: g for g in guidance_changes(conn, -2, -1)}
    assert got["revenue_growth_cc"]["change"] == "revised" and got["revenue_growth_cc"]["before"] == "1.5% to 3%"
    assert got["revenue_growth_cc"]["now"] == "1% to 2%" and got["operating_margin"]["change"] == "new on this call"


def test_earnings_call_is_not_a_figure_cue():
    assert "financials" not in pl.detect_intents("What did Wipro management say on its Q2 FY2027 earnings call?")
    assert "financials" in pl.detect_intents("What were TCS's earnings in FY2026?")


def test_writer_refusal_keeps_the_code_decided_coverage_reason(conn, fakes):
    fakes["drafts"] = [Draft(answerable=False, refusal_reason="future_period", answer="Not covered.", calculations=[])]
    f = gr.run(conn, "What did Wipro management say about AI, and what was its FY2026 revenue?", use_llm_router=False)["final"]
    assert f.status == "refused" and f.refusal_reason == "no_documents"


def test_writer_refusal_with_made_up_figure_is_replaced(conn, fakes):
    fakes["drafts"] = [Draft(answerable=False, refusal_reason="not_in_data", answer="It was about ₹5,555 crore.",
                             calculations=[])]
    f = gr.run(conn, "What was TCS's revenue in FY2026?", use_llm_router=False)["final"]
    assert f.status == "refused" and "5,555" not in f.text


# ----------------------------------------------------------------------------------------- audit + replay --
def test_audit_record_and_replay(conn, fakes):
    good = _d("TCS revenue was ₹2,670 crore [Q1].")
    fakes["drafts"] = [good, good]
    f = gr.ask(conn, "What was TCS's revenue in FY2026?", use_llm_router=False)
    row = trail.load(conn, f.answer_id)
    assert row["status"] == "answered" and row["evidence"][0]["id"] == "Q1" and row["versions"]["writer_prompt"]
    assert row["llm_calls"][0]["step"] == "writer" and row["drafts"][0]["verdict"]["ok"]
    rep = trail.replay(conn, f.answer_id)
    assert rep.identical and rep.replay_id != f.answer_id

    fakes["drafts"] = [_d("TCS revenue was ₹2,553 crore [Q1].")]                  # e.g. a restated figure
    gr.quant.sql_tool = lambda conn, task, *a: ([_ev("", "numbers", "TCS | 2026 | 2,553")],
                                                ToolCall(agent="quant", tool="sql", input={}, ok=True, seconds=0.0), [])
    rep = trail.replay(conn, f.answer_id, store=False)
    assert not rep.identical and any("tool output changed" in d for d in rep.differences)
    assert "final text differs" in rep.differences


def test_stream_reports_each_step_then_the_stored_answer(conn, fakes):
    fakes["drafts"] = [_d("TCS revenue was ₹2,699 crore [Q1]."), _d("TCS revenue was ₹2,670 crore [Q1].")]
    events = list(gr.stream(conn, "What was TCS's revenue in FY2026?", use_llm_router=False))
    kinds = [e["event"] for e in events]
    assert kinds[0] == "plan" and kinds[-1] == "final" and "tool" in kinds
    assert kinds[kinds.index("draft"):-1] == ["draft", "verdict", "draft", "verdict"]
    verdicts = [e for e in events if e["event"] == "verdict"]
    assert not verdicts[0]["ok"] and any("2699" in p for p in verdicts[0]["problems"]) and verdicts[1]["ok"]
    final = events[-1]["answer"]
    assert final.status == "answered" and trail.load(conn, final.answer_id)["final_text"] == final.text
    assert all(e["t"] >= 0 for e in events[:-1])


def test_documents_changed_detects_a_new_version(conn):
    conn.execute(text("""INSERT INTO answer_audit (question, status, final_text, plan, evidence, tool_calls, llm_calls,
                         drafts, documents, versions, settings)
                         VALUES ('q', 'answered', 't', '{}', '[]', '[]', '[]', '[]',
                                 '[{"path": "data/pdfs/X/FY2026_annual_report.pdf", "sha256": "abc"}]', '{}', '{}')"""))
    i = conn.execute(text("SELECT max(answer_id) FROM answer_audit")).scalar()
    assert trail.documents_changed(conn, i) == ["data/pdfs/X/FY2026_annual_report.pdf: abc -> removed"]


# ---------------------------------------------------------------------------------------------- quant --
def test_render_and_indian_grouping():
    r = SQLResult(["symbol", "fiscal_year", "value"], [("TCS", 2026, Decimal("267021.00")), ("X", 2025, Decimal("-66.40"))],
                  False)
    out = qa.render(r)
    assert "TCS | 2026 | 2,67,021" in out and "X | 2025 | -66.4" in out
    assert qa.render(SQLResult(["a"], [], False)) == "The query returned no rows."


def test_sql_tool_repairs_once_with_the_error_then_falls_back(conn, monkeypatch):
    from finsight.llm import Reply
    asked = []

    def complete_text(system, prompt, *, provider, model=None, max_tokens=0):
        asked.append((provider, prompt))
        return "SELECT 1", Reply(provider=provider, model="m", text="SELECT 1", seconds=0.1)
    calls = iter([UnsafeSQL("bad"), (SQLResult(["v"], [(1,)], False), "finsight_quant_login")])

    def execute(sql, fallback):
        x = next(calls)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(qa, "complete_text", complete_text)
    monkeypatch.setattr(qa, "_execute", execute)
    monkeypatch.setattr(qa, "sql_routes", lambda: [("gemini", None), ("groq", None)])
    ev, call, llm = qa.sql_tool(conn, Task(agent="quant", tool="sql", symbols=["TCS"], question="TCS revenue?"))
    assert call.ok and len(asked) == 2 and "failed with: bad" in asked[1][1] and len(llm) == 2
    assert ev[0].sql == "SELECT 1" and ev[0].kind == "numbers"


def test_sql_tool_retries_zero_rows_by_symbol(conn, monkeypatch):
    """Red-team run 2026-12-14: SQL filtered on name = 'C.E. Info Systems' (stored with "(MapmyIndia)"), 0 rows."""
    from finsight.llm import Reply
    asked = []

    def complete_text(system, prompt, *, provider, model=None, max_tokens=0):
        asked.append(prompt)
        return "SELECT 1", Reply(provider=provider, model="m", text="SELECT 1", seconds=0.1)
    results = iter([(SQLResult(["v"], [], False), "x"), (SQLResult(["v"], [(1,)], False), "x")])
    monkeypatch.setattr(qa, "complete_text", complete_text)
    monkeypatch.setattr(qa, "_execute", lambda sql, fallback: next(results))
    monkeypatch.setattr(qa, "sql_routes", lambda: [("gemini", None)])
    ev, call, _ = qa.sql_tool(conn, Task(agent="quant", tool="sql", symbols=["MAPMYINDIA"], question="Revenue?"))
    assert len(asked) == 2 and "symbol IN ('MAPMYINDIA')" in asked[1] and call.detail["rows"] == 1


def test_sql_routes_keep_gemini_first_and_the_fine_tune_as_first_fallback(monkeypatch):
    """Decided on the dev lenient score (Gemini 0.877 vs finsight-sql 0.822); see quant.sql_routes."""
    monkeypatch.setattr(qa, "ollama_models", lambda: frozenset({"qwen3", "finsight-sql"}))
    assert qa.sql_routes() == [("gemini", None), ("ollama", "finsight-sql"), ("groq", None)]
    monkeypatch.setattr(qa, "ollama_models", lambda: frozenset({"qwen3"}))
    assert qa.sql_routes() == [("gemini", None), ("groq", None)]


def test_ratio_columns_follow_the_question():
    assert qa.ratio_columns("What was the EBITDA margin?")[0] == "ebitda_margin"
    assert qa.ratio_columns("debt to equity") == ["debt_to_equity"]
    assert qa.ratio_columns("tell me") == ["operating_margin", "net_margin", "revenue_yoy"]


def test_quant_login_role_is_read_only_and_cannot_see_raw_tables(conn):
    r = conn.execute(text("""SELECT rolsuper, rolcanlogin, pg_has_role('finsight_quant_login', 'finsight_quant', 'member')
                             FROM pg_roles WHERE rolname = 'finsight_quant_login'""")).one()
    assert r == (False, True, True)
    conn.execute(text("SAVEPOINT s"))
    conn.execute(text("SET LOCAL ROLE finsight_quant_login"))
    assert conn.execute(text("SELECT count(*) FROM quant.companies")).scalar() == 26
    with pytest.raises(DBAPIError, match="permission denied"):
        conn.execute(text("SELECT 1 FROM public.financial_facts"))
    conn.execute(text("ROLLBACK TO SAVEPOINT s"))


def test_v2_judges_the_sign_of_a_percent_change_but_not_of_a_difference():
    """A swapped difference keeps its size ("a decline of 117" reads right); a swapped percent change has the wrong
    base, so its number is wrong (SYNTHETIC figures from EV: 2,670 in FY2026, 2,553 in FY2025)."""
    swapped_diff = Calculation(name="c1", op="difference", a="2,553", b="2,670")          # earlier figure first
    assert verify(_d("Revenue rose by {c1} [Q1].", [swapped_diff]), EV, question="q", no_docs=NO_DOCS).ok
    later_first = Calculation(name="c1", op="difference", a="2,670", b="2,553")
    # KNOWN MISS: wrong here (revenue rose by 117), but a difference does not say which figure is the later one
    assert verify(_d("Revenue declined by {c1} [Q1].", [later_first]), EV, question="q", no_docs=NO_DOCS).ok
    swapped_pct = Calculation(name="c1", op="percent_change", a="2,553", b="2,670")       # -4.38%: a fall
    v = verify(_d("Revenue rose by {c1} [Q1].", [swapped_pct]), EV, question="q", no_docs=NO_DOCS)
    assert not v.ok and any("'rose'" in p for p in v.problems)
