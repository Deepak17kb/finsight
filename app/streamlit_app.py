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
from datetime import date

import httpx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from finsight.api.evidence import cited_figures

API = os.getenv("FINSIGHT_API_URL", "http://localhost:8000").rstrip("/")
DEMO = os.getenv("FINSIGHT_DEMO") == "1"
PUBLIC_API = os.getenv("FINSIGHT_PUBLIC_API_URL", API).rstrip("/")
REASONS = {"no_documents": "FinSight has no documents for this company",
           "not_in_data": "the data FinSight holds does not answer it",
           "future_period": "it asks about a period after the latest reported one",
           "speculative": "it asks for advice or a forecast, which FinSight does not give",
           "unverified": "no answer could be verified against the data"}
SEVERITY = {"high": "🔴", "medium": "🟠", "low": "🟡"}
# Segment identity colours: the first three slots of the dataviz reference palette (validated all-pairs, light mode).
SEGMENT_COLORS = {"IT Services": "#257de0", "AI & Engineering": "#f47230", "Fintech": "#00b894"}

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


@st.cache_data(ttl=3600, show_spinner=False)
def evidence_png(path: str, page: int, values: str) -> tuple[bytes, int]:
    r = httpx.get(f"{API}/evidence/page.png", params={"doc": path, "page": page, "values": values}, timeout=60)
    r.raise_for_status()
    return r.content, int(r.headers.get("X-Highlights", 0))


def as_of_param() -> str | None:
    """The sidebar time machine: None means today (the live data)."""
    d = st.session_state.get("as_of")
    return None if d is None or d >= date.today() else d.isoformat()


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
    show_evidence(a)
    meta = f"answer #{a['answer_id']} · {a['seconds']:.1f} s · {a['attempts']} draft(s)"
    if a.get("problems"):
        meta += f" · {len(a['problems'])} Verifier objection(s) on the way"
    st.caption(meta)


def show_evidence(a: dict) -> None:
    """The cited pages as images, every figure the answer attributes to that source highlighted on the page."""
    docs = [s for s in a.get("sources", []) if doc_link(s["citation"]) and "#page=" in s["citation"]]
    if not docs or a.get("answer_id") is None:
        return
    if not st.toggle("🔍 Check it on the page: the cited pages, with the answer's figures highlighted",
                     key=f"ev-{a['answer_id']}"):
        return
    backed = cited_figures(a["text"])
    cols = st.columns(min(len(docs), 2))
    for k, s in enumerate(docs):
        path, page = s["citation"].split("#page=")
        vals = backed.get(s["id"], [])
        with cols[k % len(cols)]:
            try:
                png, hits = evidence_png(path, int(page), ",".join(vals))
            except httpx.HTTPError as err:
                st.caption(f"**{s['id']}** · page not available ({err})")
                continue
            if hits:
                note = f"{hits} highlighted: where the answer's figures appear on the page"
            elif vals:
                note = "the answer's figures for this source are computed from it, so none is printed as is"
            else:
                note = "cited for what it says, not for a figure"
            st.markdown(f"**{s['id']}** · [{doc_name(s['citation'])}]({doc_link(s['citation'])}) · {note}")
            st.image(png, width="stretch")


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
            if t.get("as_of"):
                st.caption(f"🕰️ asked as known on {t['as_of']}")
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
    turn = {"question": q, "events": [], "final": None, "as_of": as_of_param()}
    with st.chat_message("user"):
        st.markdown(q)
        if turn["as_of"]:
            st.caption(f"🕰️ asked as known on {turn['as_of']}")
    with st.chat_message("assistant"):
        with st.status("Working…", expanded=True) as box:
            try:
                params = {"question": q, "session_id": session_id()}
                if as_of_param():
                    params["as_of"] = as_of_param()
                with httpx.stream("GET", f"{API}/ask/stream", params=params, timeout=None) as r:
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
        d = get_json(f"/companies/{sym}", as_of=as_of_param())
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

**Check it yourself:** open the cited page of any answer with its figures highlighted; set the time machine in
the sidebar to see what FinSight would have said on an earlier date; rank all 26 companies in the **Screener**;
and see every error FinSight's checks found in the companies' own filings on **Data trust**.
Measured results, including what did not work, are in the project README.
""")


# ---------------------------------------------------------------------------------------------- screener --
def fmt_metric(v: float | None, unit: str) -> str:
    if v is None:
        return "n/a"
    return {"%": pct(v), "x": f"{v:.2f}x", "INR crore": f"₹{indian(v)} cr"}.get(unit, f"{v}")


def screener_page() -> None:
    st.title("Peer screener")
    st.caption("All 26 companies ranked on one measure, computed by the ratio engine from checked filings, as known "
               "on the date in the sidebar. Hover a bar or dot for its value; the table below lists every company.")
    base = get_json("/screener", as_of=as_of_param())
    metrics, periods = base["metrics"], base["periods"]
    if not periods:
        st.info("No period has enough companies reported on this date.")
        return
    c1, c2 = st.columns(2)
    mk = c1.selectbox("Measure", list(metrics), format_func=metrics.get, index=list(metrics).index("operating_margin"))
    offered = [p for p in periods if mk != "roe" or p["key"].startswith("annual")]
    labels = {p["key"]: p["label"] for p in offered}
    pk = c2.selectbox("Period", list(labels), format_func=labels.get)
    d = get_json("/screener", metric=mk, period=pk, as_of=as_of_param())
    rows = pd.DataFrame(d["rows"])
    if rows.empty:
        st.info("No company has this measure for this period.")
        return
    unit, better = d["unit"], d["higher_is_better"]
    best, worst = rows.iloc[0], rows.iloc[-1]
    t = st.columns(3)
    t[0].metric("Best" + ("" if better else " (lowest)"), fmt_metric(best.value, unit), best["name"], delta_color="off")
    t[1].metric("Median of all companies", fmt_metric(float(rows.value.median()), unit),
                f"{len(rows)} companies, {d['period_label']}", delta_color="off")
    t[2].metric("Weakest", fmt_metric(worst.value, unit), worst["name"], delta_color="off")

    order = rows.sort_values("value", ascending=better)              # the best ends up at the top of the bars
    fig = go.Figure()
    for seg, color in SEGMENT_COLORS.items():
        part = order[order.segment == seg]
        fig.add_bar(y=part["name"], x=part.value, orientation="h", name=seg, marker_color=color,
                    marker_cornerradius=4, customdata=part[["rank", "rank_in_segment", "segment_median"]],
                    hovertemplate="<b>%{y}</b><br>" + d["label"] + ": %{x}" + (" %" if unit == "%" else "") +
                                  "<br>rank %{customdata[0]} of " + str(len(rows)) +
                                  " · %{customdata[1]} in segment (median %{customdata[2]})<extra></extra>")
    fig.update_layout(height=26 * len(rows) + 90, barmode="overlay", bargap=0.25, plot_bgcolor="white",
                      margin=dict(t=30, b=10, l=10, r=20),
                      legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0),
                      yaxis=dict(categoryorder="array", categoryarray=list(order["name"]), title=None, automargin=True),
                      xaxis=dict(gridcolor="#ececec", zerolinecolor="#999999", title=None, automargin=True,
                                 ticksuffix="%" if unit == "%" else ""))
    st.markdown(f"**{d['label']}, {d['period_label']} ({unit})**" + ("" if better else " · lower is better"))
    st.plotly_chart(fig, width="stretch")

    sc = pd.DataFrame(d["scatter"])
    if not sc.empty:
        st.subheader(f"Growth vs margin, {d['period_label']}")
        st.caption("Each dot is a company: across = revenue growth on a year earlier, up = operating margin, size = "
                   "revenue. The dashed lines are the medians, so the top-right quarter grows faster and earns more "
                   "than the typical company here. The largest companies and the extremes are labelled.")
        label = set(sc.nlargest(6, "revenue_cr").symbol) | {sc.loc[sc[c].idxmax(), "symbol"] for c in
                                                             ("revenue_growth", "operating_margin")} \
            | {sc.loc[sc[c].idxmin(), "symbol"] for c in ("revenue_growth", "operating_margin")}
        size = 10 + 34 * (sc.revenue_cr / sc.revenue_cr.max()) ** 0.5
        fig = go.Figure()
        for seg, color in SEGMENT_COLORS.items():
            m = sc.segment == seg
            part = sc[m]
            fig.add_scatter(x=part.revenue_growth, y=part.operating_margin, name=seg, mode="markers+text",
                            text=[x if x in label else "" for x in part.symbol], textposition="top center",
                            textfont=dict(color="#333333", size=11),
                            marker=dict(color=color, size=size[m], opacity=0.85, line=dict(color="white", width=2)),
                            customdata=part[["name", "revenue_cr"]],
                            hovertemplate="<b>%{customdata[0]}</b><br>revenue growth %{x:.1f}%<br>operating margin "
                                          "%{y:.1f}%<br>revenue ₹%{customdata[1]:,.0f} cr<extra></extra>")
        fig.add_vline(x=float(sc.revenue_growth.median()), line_dash="dash", line_color="#bbbbbb", line_width=1)
        fig.add_hline(y=float(sc.operating_margin.median()), line_dash="dash", line_color="#bbbbbb", line_width=1)
        fig.update_layout(height=540, margin=dict(t=30, b=10, l=10, r=20), plot_bgcolor="white",
                          legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0),
                          xaxis=dict(title="Revenue growth, % on a year earlier", gridcolor="#ececec",
                                     zerolinecolor="#999999", automargin=True, ticksuffix="%"),
                          yaxis=dict(title="Operating margin, %", gridcolor="#ececec", zerolinecolor="#999999",
                                     automargin=True, ticksuffix="%"))
        st.plotly_chart(fig, width="stretch")

    st.subheader("Every company")
    table = rows.rename(columns={"rank": "Rank", "name": "Company", "symbol": "Symbol", "segment": "Segment",
                                 "value": f"{d['label']} ({unit})", "rank_in_segment": "Rank in segment",
                                 "segment_median": f"Segment median ({unit})"})
    st.dataframe(table[["Rank", "Company", "Symbol", "Segment", f"{d['label']} ({unit})", "Rank in segment",
                        f"Segment median ({unit})"]], hide_index=True, width="stretch")
    if d["missing"]:
        st.caption("Not ranked (no figure for this period): " + ", ".join(d["missing"]))
    st.caption(d["note"] + f" As known on {d['as_of']}.")


# -------------------------------------------------------------------------------------------- data trust --
KIND_ICONS = {"filing_error": "🚨", "our_extraction": "🛠️", "classification": "🔀", "regrouping": "🔁",
              "restatement": "✏️", "explained": "ℹ️"}


def fmt_fact(metric: str, v: float | None) -> str:
    if v is None:
        return "n/a"
    if metric.startswith("eps"):
        return f"₹{v:.2f}"
    return f"₹{indian(v / 1e7, 1 if abs(v) < 1e9 else 0)} cr"


def trust_page() -> None:
    st.title("Data trust: how FinSight checks its own numbers")
    st.caption("Every figure is loaded twice where it can be: from the exchange's XBRL filing and from the annual "
               "report or results PDF. The two are compared, quarters must add up to the year, and an anomaly model "
               "looks for strange movements. This page shows what those checks found. Values are never edited.")
    t = get_json("/trust")
    cc, issues = t["crosscheck"], t["issues"]
    caught = [i for i in issues if i["kind"] == "filing_error"]
    m = st.columns(4)
    m[0].metric("Fact versions stored", indian(t["facts"]["total"]),
                f"{indian(t['facts']['by_source'].get('xbrl'))} XBRL · {indian(t['facts']['by_source'].get('pdf'))} PDF",
                delta_color="off")
    m[1].metric("XBRL vs PDF figures that match", f"{cc['matched']} of {cc['compared']}",
                f"{cc['mismatched']} differences, every one explained", delta_color="off")
    m[2].metric("Errors found in companies' own filings", len(caught), "kept out of every answer", delta_color="off")
    m[3].metric("Open data-quality flags", t["flags"]["open"], "nothing unexplained", delta_color="off")

    st.subheader("🚨 Errors caught in the companies' own filings")
    st.caption("These are mistakes in what the companies filed with the exchange. FinSight does not fix them by hand: "
               "it uses the audited PDF figure, or leaves the period out.")
    for i in caught:
        trust_card(i)
    ours = [i for i in issues if i["kind"] == "our_extraction"]
    if ours:
        st.subheader("🛠️ FinSight's own mistakes, caught by the same checks")
        for i in ours:
            trust_card(i)
    rest = [i for i in issues if i["kind"] not in ("filing_error", "our_extraction")]
    if rest:
        st.subheader("Differences that are not errors")
        st.caption("Both values are right; the company presents them differently. FinSight keeps both and never "
                   "mixes versions within a period.")
        for i in rest:
            with st.expander(f"{KIND_ICONS[i['kind']]} {i['symbol']} · {', '.join(i['metrics'][:3])}"
                             f"{' …' if len(i['metrics']) > 3 else ''} · {i['period']} · {i['kind_label']}"):
                trust_body(i)

    rs = t["restatements"]
    if rs:
        st.subheader("✏️ Restatements: what was known, and when")
        st.caption("FinSight stores every version of a figure with the date it became public, so a question can be "
                   "answered as it would have been on any day (the time machine in the sidebar of the Ask, Company "
                   "and Screener pages).")
        st.dataframe(pd.DataFrame([{"Company": r["symbol"], "Figure": r["metric"].replace("_", " "),
                                    "Period": r["period"], "First value": fmt_fact(r["metric"], r["first_value"]),
                                    "Known from": r["first_known"], "Replaced by": fmt_fact(r["metric"], r["new_value"]),
                                    "Known from ": r["new_known"],
                                    "Change": "n/a" if r["change_pct"] is None else f"{r['change_pct']:+.2f}%"}
                                   for r in rs]), hide_index=True, width="stretch")
    if t["price_anomalies"]:
        st.subheader("📉 Price checks")
        for a in t["price_anomalies"]:
            st.markdown(f"- **{a['symbol']}** {a['date']}: {a['detail']} "
                        f"({'excluded from returns' if a['exclude'] else 'kept: genuine'})")
    st.caption(t["note"])


def trust_card(i: dict) -> None:
    metrics = i["metrics"]
    more = f" and {len(metrics) - 4} more" if len(metrics) > 4 else ""
    with st.container(border=True):
        st.markdown(f"**{i['symbol']}** · {i['period']} · {', '.join(metrics[:4])}{more}")
        trust_body(i)


def trust_body(i: dict) -> None:
    st.markdown(i["note"])
    st.markdown(f"**Found by:** {i['found_by']} · **What FinSight does:** {i['action']}")
    if i["examples"]:
        st.dataframe(pd.DataFrame([{"Figure": e["metric"].replace("_", " "), "Period": e["period"],
                                    "XBRL filing": fmt_fact(e["metric"], e["xbrl"]),
                                    "PDF": fmt_fact(e["metric"], e["other"]),
                                    "Gap": "n/a" if e["gap_pct"] is None else f"{e['gap_pct']:+.1f}%",
                                    "PDF page": doc_link(e["citation"]) if e["citation"] else None}
                                   for e in i["examples"]]),
                     hide_index=True, width="stretch",
                     column_config={"PDF page": st.column_config.LinkColumn("PDF page", display_text="open")})
    elif i["citation"] and doc_link(i["citation"]):
        st.markdown(f"Source: [{doc_name(i['citation'])}]({doc_link(i['citation'])})")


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
    page = st.sidebar.radio("FinSight", ["Ask", "Company", "Screener", "Data trust", "Red team", "About"])
    if page in ("Ask", "Company", "Screener"):
        st.session_state.setdefault("as_of", date.today())
        st.sidebar.date_input("🕰️ Time machine: as known on", key="as_of", min_value=date(2018, 4, 1),
                              max_value=date.today(),
                              help="FinSight then uses only what had been filed by that date: later results, "
                                   "restatements and documents are invisible to every agent.")
        if as_of_param():
            st.sidebar.warning(f"Time machine on: FinSight sees only what was public on {as_of_param()}.")
    if DEMO:
        st.sidebar.info("**Hosted demo.** Figures, prices and governance data for 26 companies. Document search "
                        "(annual reports, call transcripts) runs only in the full local system, so commentary "
                        "questions are declined here, with the reason. Questions are capped per hour (free LLM tiers).")
    {"Ask": ask_page, "Company": company_page, "Screener": screener_page, "Data trust": trust_page,
     "Red team": redteam_page, "About": about_page}[page]()


if __name__ == "__main__":          # streamlit runs the script as __main__; importing it (tests) draws nothing
    main()
