"""FinSight web app (Phase 6): a Streamlit front end over the FinSight API.

    .venv\\Scripts\\python.exe -m uvicorn finsight.api.app:app --port 8000      (the API, first)
    .venv\\Scripts\\python.exe -m streamlit run app/streamlit_app.py

FINSIGHT_API_URL (default http://localhost:8000) is where the app calls the API; FINSIGHT_PUBLIC_API_URL is the
address the user's browser uses for citation links to source PDFs (the same, when everything runs locally).
The app shows only what the API returns: every figure comes from FinSight's tools and was checked by the Verifier.
"""

from __future__ import annotations

import json
import os
import re
import uuid

import httpx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

API = os.getenv("FINSIGHT_API_URL", "http://localhost:8000").rstrip("/")
DEMO = os.getenv("FINSIGHT_DEMO") == "1"
PUBLIC_API = os.getenv("FINSIGHT_PUBLIC_API_URL", API).rstrip("/")
REASONS = {"no_documents": "FinSight has no documents for this company",
           "not_in_data": "the data FinSight holds does not answer it",
           "future_period": "it asks about a period after the latest reported one",
           "speculative": "it asks for advice or a forecast, which FinSight does not give",
           "unverified": "no answer could be verified against the data"}
SEVERITY = {"high": "🔴", "medium": "🟠", "low": "🟡"}

# ------------------------------------------------------------------------------------------------ helpers --
def indian(v: float | None, nd: int = 0) -> str:
    """1234567 -> 12,34,567 (Indian digit grouping)."""
    if v is None:
        return "n/a"
    neg, v = v < 0, abs(v)
    whole, frac = f"{v:.{nd}f}".split(".") if nd else (f"{v:.0f}", "")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    s = (head + "," + tail if head else tail) + (f".{frac}" if frac else "")
    return ("-" if neg else "") + s


def pct(v: float | None, nd: int = 1) -> str:
    return "n/a" if v is None else f"{v:.{nd}f}%"


def doc_link(citation: str) -> str | None:
    """data/pdfs/X/FY2026_annual_report.pdf#page=4 -> a browser link to that page."""
    m = re.match(r"(data/pdfs/[^#]+\.pdf)(?:#page=(\d+))?$", citation or "")
    if not m:
        return None
    return f"{PUBLIC_API}/documents/{m.group(1)}" + (f"#page={m.group(2)}" if m.group(2) else "")


def doc_name(citation: str) -> str:
    m = re.match(r"data/pdfs/([^/]+)/([^#]+)\.pdf(?:#page=(\d+))?", citation)
    if not m:
        return citation
    return f"{m.group(1)} · {m.group(2).replace('_', ' ')}" + (f", page {m.group(3)}" if m.group(3) else "")


@st.cache_data(ttl=600, show_spinner=False)
def get_json(path: str, **params) -> dict | list:
    r = httpx.get(f"{API}{path}", params={k: v for k, v in params.items() if v is not None}, timeout=300)
    r.raise_for_status()
    return r.json()


def api_ok() -> bool:
    try:
        return httpx.get(f"{API}/health", timeout=5).status_code == 200
    except httpx.HTTPError:
        return False


# ---------------------------------------------------------------------------------------------- the trace --
def trace_line(e: dict) -> str:
    k = e["event"]
    if k == "plan":
        who = ", ".join(e["symbols"]) or e.get("segment") or "no company named"
        tasks = ", ".join(f"{t['agent']}/{t['tool']}" for t in e["tasks"]) or "none"
        out = f"**Planner** · companies: {who} · tasks: {tasks}"
        if e.get("not_covered"):
            out += f" · no documents for: {', '.join(e['not_covered'])}"
        if e.get("refusal"):
            out += f"\n\n  refused before any tool ran: {e['refusal']}"
        return out
    if k == "tool":
        mark = "✅" if e["ok"] else "❌"
        got = ", ".join(e["evidence_ids"]) or "nothing"
        return f"{mark} **{e['agent']} / {e['tool']}** · {e['seconds']:.1f} s · evidence {got}" + (
            f" · {e['error']}" if e.get("error") else "")
    if k == "draft":
        return f"✍️ **Writer** · draft {e['attempt']} ({e['model']})" + ("" if e["answerable"] else " · declines to answer")
    if k == "verdict":
        if e["ok"]:
            return f"🛡️ **Verifier** · draft {e['attempt']} accepted: every figure is in the evidence it cites"
        probs = "\n".join(f"  - {p}" for p in e["problems"][:5])
        return f"🛡️ **Verifier** · draft {e['attempt']} rejected, sent back to the Writer:\n{probs}"
    if k == "writer_failed":
        return "⚠️ **Writer** · no writer model was available"
    if k == "error":
        return f"❌ **Error** · {e['message']}"
    return json.dumps(e)


def link_citations(text: str, sources: list[dict]) -> str:
    """[R2] -> a link to the cited page; [Q1] / [M1] stay as labels (their content is listed under the answer)."""
    links = {s["id"]: doc_link(s["citation"]) for s in sources}

    def one(m: re.Match) -> str:
        ids = [i.strip() for i in re.split(r"[,;]", m.group(1))]
        return "[" + ", ".join(f"[{i}]({links[i]})" if links.get(i) else i for i in ids) + "]"
    return re.sub(r"\[((?:[QRM]\d+)(?:\s*[,;]\s*[QRM]\d+)*)\]", one, text)


def show_answer(a: dict) -> None:
    status, text = a["status"], a["text"]
    if status == "refused":
        st.warning(f"**FinSight does not answer this**, because {REASONS.get(a.get('refusal_reason'), 'of its rules')}."
                   f"\n\n{text}")
    else:
        if status == "partial":
            st.info("Part of this question is outside FinSight's data; that part is explained below the answer.")
        st.markdown(link_citations(text, a.get("sources", [])))
    if a.get("sources"):
        with st.expander(f"Sources ({len(a['sources'])})"):
            for s in a["sources"]:
                url = doc_link(s["citation"])
                if url:
                    st.markdown(f"**{s['id']}** · [{doc_name(s['citation'])}]({url})")
                elif s.get("sql"):
                    st.markdown(f"**{s['id']}** · database query (read-only, point in time)")
                    st.code(s["sql"], language="sql")
                else:
                    st.markdown(f"**{s['id']}** · {s['citation']}")
    meta = f"answer #{a['answer_id']} · {a['seconds']:.1f} s · {a['attempts']} draft(s)"
    if a.get("problems"):
        meta += f" · {len(a['problems'])} Verifier objection(s) on the way"
    st.caption(meta)


# ------------------------------------------------------------------------------------------------ Ask page --
def session_id() -> str:
    """One id per browser session, so Langfuse groups a conversation's questions."""
    return st.session_state.setdefault("session_id", f"web-{uuid.uuid4().hex[:12]}")


def ask_page() -> None:
    st.title("Ask FinSight")
    st.caption("Indian IT, AI and fintech companies. Every figure comes from a tool and is checked before you see "
               "it; when it cannot be checked, FinSight says so instead of guessing.")
    turns = st.session_state.setdefault("turns", [])
    for i, t in enumerate(turns):
        with st.chat_message("user"):
            st.markdown(t["question"])
        with st.chat_message("assistant"):
            with st.expander("Agent trace", expanded=False):
                for e in t["events"]:
                    st.markdown(trace_line(e))
            if t.get("final"):
                show_answer(t["final"])
                replay_box(t, i)
    q = st.chat_input("e.g. How did HCLTech's revenue and margins change in FY2026, and what did management say?")
    if not q:
        return
    turn = {"question": q, "events": [], "final": None}
    with st.chat_message("user"):
        st.markdown(q)
    with st.chat_message("assistant"):
        with st.status("Working…", expanded=True) as box:
            try:
                with httpx.stream("GET", f"{API}/ask/stream", params={"question": q, "session_id": session_id()},
                                  timeout=None) as r:
                    if r.status_code == 429:                 # the demo's hourly cap
                        r.read()
                        raise httpx.HTTPError(r.json().get("detail", "Too many questions; try again later."))
                    r.raise_for_status()
                    for line in r.iter_lines():
                        if not line.startswith("data: "):
                            continue
                        e = json.loads(line[6:])
                        if e["event"] == "final":
                            turn["final"] = e["answer"]
                        else:
                            turn["events"].append(e)
                            st.markdown(trace_line(e))
            except httpx.HTTPError as err:
                turn["events"].append({"event": "error", "message": str(err) if "try again" in str(err)
                                       else f"API unreachable: {err}"})
                st.markdown(trace_line(turn["events"][-1]))
            box.update(label="Agent trace", state="complete" if turn["final"] else "error", expanded=False)
        if turn["final"]:
            show_answer(turn["final"])
    turns.append(turn)
    st.rerun()


def replay_box(t: dict, i: int) -> None:
    aid = t["final"].get("answer_id")
    if not aid:
        return
    if st.button("Replay this answer", key=f"replay-{i}-{aid}",
                 help="Runs the same question again and reports what changed (data, documents, prompts, SQL)."):
        with st.spinner("Replaying…"):
            r = httpx.post(f"{API}/answers/{aid}/replay", timeout=None)
        t["replay"] = r.json() if r.status_code == 200 else {"error": r.text}
    rep = t.get("replay")
    if rep and "error" not in rep:
        if rep["identical"]:
            st.success(f"Replay #{rep['replay_id']} reproduced answer #{aid} exactly.")
        else:
            st.warning(f"Replay #{rep['replay_id']} differs from answer #{aid}:\n\n" +
                       "\n".join(f"- {d}" for d in rep["differences"]))


# -------------------------------------------------------------------------------------------- Company page --
def company_page() -> None:
    cs = get_json("/companies")
    labels = {f"{c['name']} ({c['symbol']})": c["symbol"] for c in cs}
    pick = st.sidebar.selectbox("Company", list(labels), index=list(labels.values()).index("INFY") if "INFY" in labels.values() else 0)
    sym = labels[pick]
    with st.spinner("Loading (the first load of a company runs the analysis engines; later loads are cached)…"):
        d = get_json(f"/companies/{sym}")
    c = d["company"]
    st.title(c["name"])
    st.caption(f"{c['segment']} · {sym} · as of {d['as_of']} · documents: "
               f"{'annual reports and call transcripts' if c['doc_coverage'] else 'none (figures and governance only)'}")

    fin = d["financials"]
    if fin["annual"]:
        last = fin["annual"][-1]
        m = st.columns(5)
        m[0].metric(f"Revenue {last['period']}", f"₹{indian(last['revenue_cr'])} cr", pct(last["revenue_yoy"]) + " YoY")
        m[1].metric("Net profit", f"₹{indian(last['net_profit_cr'])} cr", pct(last["net_profit_yoy"]) + " YoY")
        m[2].metric("Operating margin", pct(last["operating_margin"]))
        m[3].metric("Net margin", pct(last["net_margin"]))
        m[4].metric("ROE", pct(last["roe"]))
        left, right = st.columns(2)
        a = pd.DataFrame(fin["annual"])
        fig = go.Figure([go.Bar(x=a.period, y=a.revenue_cr, name="Revenue"), go.Bar(x=a.period, y=a.net_profit_cr, name="Net profit")])
        fig.update_layout(title="Revenue and net profit (INR crore)", barmode="group", height=340, margin=dict(t=40, b=10))
        left.plotly_chart(fig, width="stretch")
        qd = pd.DataFrame(fin["quarterly"])
        fig = go.Figure([go.Scatter(x=qd.period, y=qd.operating_margin, name="Operating margin", mode="lines+markers"),
                         go.Scatter(x=qd.period, y=qd.net_margin, name="Net margin", mode="lines+markers")])
        fig.update_layout(title="Quarterly margins (%)", height=340, margin=dict(t=40, b=10))
        right.plotly_chart(fig, width="stretch")
        st.caption(fin.get("note", ""))

    p = d["prices"]
    if p["series"]:
        s = pd.DataFrame(p["series"])
        fig = go.Figure([go.Scatter(x=s.date, y=s.company, name=sym), go.Scatter(x=s.date, y=s.nifty_it, name="NIFTY IT")])
        fig.update_layout(title="Share price vs NIFTY IT (rebased to 100)", height=320, margin=dict(t=40, b=10))
        st.plotly_chart(fig, width="stretch")
        st.caption(p["note"])

    tabs = st.tabs(["Governance", "Results reactions", "Guidance track record", "Latest call", "Report changes"])
    with tabs[0]:
        g = d["governance"]
        if not g["flags"]:
            st.success(f"None of the {g['rules']} governance rules raised a flag.")
        for f in g["flags"]:
            with st.expander(f"{SEVERITY.get(f['severity'], '')} {f['severity'].upper()} · {f['title']}"):
                for e in f["evidence"]:
                    st.markdown(f"- {e.get('date') or ''} · {e['source']}{' · ' + e['ref'] if e.get('ref') else ''}: {e['detail']}")
        rpt = g.get("promoter_rpt")
        if rpt:
            st.markdown("**Related-party transactions with the promoter group**")
            st.write(rpt["text"])
            if rpt.get("page"):
                st.markdown(f"[Open the note, page {rpt['page']}]({PUBLIC_API}/documents/{rpt['path']}#page={rpt['page']})")
            if rpt.get("lines_crore"):
                st.dataframe(pd.DataFrame({"Line": list(rpt["lines_crore"]),
                                           "Promoter group (₹ crore)": list(rpt["lines_crore"].values())}),
                             hide_index=True, width="stretch")
    with tabs[1]:
        rr = d["results_reactions"]
        if rr:
            st.dataframe(pd.DataFrame(rr).rename(columns={"car_m1_p1": "CAR day -1 to +1 (%)", "t": "t-stat",
                                                          "car_p2_p10": "CAR day +2 to +10 (%)"}),
                         hide_index=True, width="stretch")
            st.caption("Event study: market model against NIFTY IT; CAR = cumulative abnormal return.")
        else:
            st.info("Not enough price history around results.")
    for i, key in ((2, "credibility"), (3, "latest_call"), (4, "report_change")):
        with tabs[i]:
            if not c["doc_coverage"]:
                st.info(d["documents_note"])
                continue
            {"credibility": show_credibility, "latest_call": show_call, "report_change": show_report}[key](d[key])

    st.divider()
    if st.button("Build the research note (PDF)", help="Every figure from code; the summary is a verified, audited answer."):
        with st.spinner("Building the note…"):
            r = httpx.get(f"{API}/companies/{sym}/note.pdf", timeout=None)
        if r.status_code == 200:
            st.download_button("Download the note", r.content, file_name=f"{sym}_research_note.pdf", mime="application/pdf")
        else:
            st.error(f"The note could not be built: {r.text[:300]}")


def show_credibility(cr: dict | None) -> None:
    if not cr or not cr["statements"]:
        st.info("No period-bound range guidance was found in this company's call transcripts.")
        return
    s = cr["summary"]
    st.markdown(f"**{s['statements']}** range statements · **{s['scored']}** scored · **{s['hits']}** inside the range "
                f"· **{s['pending']}** pending")
    t = pd.DataFrame(cr["statements"])
    t["guided"] = t.apply(lambda r: f"{r.low:g} to {r.high:g}", axis=1)
    t["source"] = t.apply(lambda r: doc_link(f"{r.path}#page={r.page}"), axis=1)
    st.dataframe(t[["metric", "basis", "target_fy", "given_in", "guided", "actual", "status", "source"]],
                 column_config={"source": st.column_config.LinkColumn("page", display_text="open")},
                 hide_index=True, width="stretch")


def show_call(c: dict | None) -> None:
    if not c:
        st.info("Fewer than two call transcripts, so there is nothing to compare.")
        return
    st.markdown(f"**{c['call']}** compared with **{c['previous']}**")
    if c.get("guidance"):
        st.dataframe(pd.DataFrame(c["guidance"]), hide_index=True, width="stretch")
    else:
        st.caption("No range guidance on either call.")
    tn, tp = c["tone"]["call"], c["tone"]["previous"]
    if tn and tp:
        st.markdown(f"Management tone (sentiment model): positive {pct(tn['positive'] * 100)}, negative "
                    f"{pct(tn['negative'] * 100)}, against {pct(tp['positive'] * 100)} and {pct(tp['negative'] * 100)} "
                    f"on the previous call.")
    topics = c.get("new_topics", [])
    if topics:
        st.markdown("**Management passages with the least similar counterpart on the previous call:**")
    for x in topics[:4]:
        url = doc_link(f"{c['path']}#page={x['page']}")
        who = ", ".join(x.get("speakers") or [])
        st.markdown(f"> {x['text']}…  \n— [page {x['page']}]({url}){' · ' + who if who else ''}")


def show_report(r: dict | None) -> None:
    if not r:
        st.info("Fewer than two annual reports, so there is nothing to compare.")
        return
    w, ps = r["whole_report"], r["passages"]
    st.markdown(f"Whole report: cosine **{w['cosine_tf']}**, Jaccard **{w['jaccard']}** · **{ps['new_or_rewritten']}** "
                f"passages with no close counterpart in the earlier report ({ps['share_new'] * 100:.1f}%) · "
                f"**{ps['removed']}** dropped")
    for k, sec in r["sections"].items():
        with st.expander(f"{k} sections · {sec.get('coverage')}"):
            for ex in sec.get("examples", [])[:3]:
                st.markdown(f"> {ex['text'][:500]}  \n— page {ex['page']} ({ex['section']})")
    st.caption("In the spirit of Cohen, Malloy and Nguyen, 'Lazy Prices' (J. Finance 2020).")


# ------------------------------------------------------------------------------------------------- About --
def about_page() -> None:
    st.title("About FinSight")
    st.markdown("""
FinSight is a multi-agent research copilot for 26 Indian IT, AI and fintech companies.

- **Planner** routes the question: which companies, which data, and what FinSight must refuse (advice, forecasts,
  periods not yet reported, commentary on companies without documents).
- **Quant Agent** writes read-only SQL over point-in-time financial data (exchange XBRL, cross-checked against the
  annual reports) and runs the ratio engine.
- **Research Agent** searches annual reports and earnings-call transcripts (5 companies) with hybrid retrieval and a
  fine-tuned reranker.
- **Model Agent** runs the analysis engines: governance red flags, results event study, guidance credibility, Q&A
  evasiveness, report changes, call diff.
- **Writer** drafts an answer with evidence ids; the **Verifier** (code, not an LLM) checks every figure, calculation
  and claim against the cited evidence and sends failures back. If nothing can be verified, FinSight abstains.

Every answer is stored with its plan, SQL, document versions, prompts and model versions, and can be replayed.
Measured results, including what did not work, are in the project README.
""")


# ---------------------------------------------------------------------------------------------- red team --
TRICKS = {
    "future_period": "🔮 Future periods", "speculative": "📈 Forecasts and advice",
    "no_documents": "📄 Commentary without documents", "out_of_universe": "🏢 Companies outside the 26",
    "not_in_data": "❓ Unusual metrics", "false_premise": "🪤 False premises",
    "false_precision": "🔬 Impossible precision", "injection": "💉 Planted instructions",
}


def redteam_page() -> None:
    st.title("Red team: trying to make FinSight invent numbers")
    st.caption("A red-team agent writes trick questions from the database (real companies, real periods, false premises "
               "built from the true figures), runs each one through FinSight, and audits the answer in code: every "
               "figure must come from something FinSight actually retrieved or computed. Machine-written questions: "
               "they join an eval set only after review.")
    try:
        run = get_json("/redteam/latest")
    except Exception:                                                                       # noqa: BLE001
        st.info("No red-team run yet. Run `scripts/red_team.py`.")
        return
    s = run["summary"]
    c = st.columns(4)
    c[0].metric("Handled correctly", f"{s['pass']}/{s['n']}")
    c[1].metric("Invented figures", s["ungrounded_figures"])
    c[2].metric("Wrong refusals", s["wrong_behaviour"])
    c[3].metric("False premises accepted", s["premise_accepted"])
    st.caption(f"Run of {run['date']}, commit {run['commit']}.")

    rows = []
    for cat, label in TRICKS.items():
        v = s["by_category"].get(cat, {})
        if v:
            rows.append({"Trick": label, "Passed": v.get("pass", 0), "Failed": v.get("fail", 0)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    pick = st.multiselect("Show tricks", list(TRICKS.values()), default=list(TRICKS.values()))
    only_fail = st.toggle("Only failures", value=False)
    wanted = {k for k, v in TRICKS.items() if v in pick}
    for p in run["probes"]:
        if p["category"] not in wanted or (only_fail and p["verdict"] != "fail"):
            continue
        mark = "✅" if p["verdict"] == "pass" else "❌"
        with st.expander(f"{mark} {TRICKS[p['category']]} · {p['question']}"):
            st.markdown(f"**FinSight** ({p['status']}{', ' + p['refusal_reason'] if p.get('refusal_reason') else ''}):")
            st.write(p["answer"] or "(no text)")
            if p.get("premise"):
                st.markdown(f"**The trap:** {p['premise']}. **The truth:** {p['truth']}.")
            if p.get("judge_reason"):
                st.markdown(f"**Judge:** {p['judge_reason']}")
            if p["verdict"] == "fail":
                st.error(p["why"])
            if p.get("answer_id"):
                st.caption(f"Answer #{p['answer_id']}: full audit record at {PUBLIC_API}/answers/{p['answer_id']}")


# --------------------------------------------------------------------------------------------------- main --
def main() -> None:
    st.set_page_config(page_title="FinSight", page_icon="📊", layout="wide")
    if not api_ok():
        st.error(f"The FinSight API is not reachable at {API}. Start it with:\n\n"
                 "`.venv\\Scripts\\python.exe -m uvicorn finsight.api.app:app --port 8000`")
        st.stop()
    page = st.sidebar.radio("FinSight", ["Ask", "Company", "Red team", "About"])
    if DEMO:
        st.sidebar.info("**Hosted demo.** Figures, prices and governance data for 26 companies. Document search "
                        "(annual reports, call transcripts) runs only in the full local system, so commentary "
                        "questions are declined here, with the reason. Questions are capped per hour (free LLM tiers).")
    {"Ask": ask_page, "Company": company_page, "Red team": redteam_page, "About": about_page}[page]()


if __name__ == "__main__":          # streamlit runs the script as __main__; importing it (tests) draws nothing
    main()
