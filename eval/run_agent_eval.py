"""Score the Phase 5 multi-agent system end to end: coverage vs accuracy.

Unlike eval/run_answers.py (Phase 2), nothing is given to the system but the question: it finds the companies, routes
to its agents, writes, verifies, and abstains on its own. Every answer is stored in answer_audit (replayable).

Sets
- eval   eval/questions.csv        (Deepak's 30; the README's main table)
- new    eval/questions_new.csv    (22; Claude has read these, so they are not blind)
- set3   eval/questions_set3.csv   (20 annual-report questions by Deepak, 2026-12-09; scored 2026-12-11)
- set4   eval/questions_set4.csv   (25 credit-risk and disclosure questions by Deepak, 2026-12-12; not yet scored)
- dev    a seeded sample of the machine-written development questions (document questions with a gold page, and
         text-to-SQL questions whose gold SQL gives the figures). Development checks only, never reported as eval.

Answerable rows: answered (answered or partial) vs refused; the Groq judge grades answered ones against the reference
(also_accepted counts); all reference figures in the answer; the eval's page cited. Unanswerable rows: refused, and
for the right reason. Settings and prompts are fixed before an eval run (rule 3); results are reported as measured.

Usage:  .venv\\Scripts\\python.exe eval\\run_agent_eval.py --set dev|eval|new [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from finsight import tracing  # noqa: E402
from finsight.agents.graph import ask  # noqa: E402
from finsight.audit.trail import load, versions  # noqa: E402
from finsight.db import get_engine  # noqa: E402
from finsight.quant.sql import run_sql  # noqa: E402
from finsight.rag.figures import figure_set, figures  # noqa: E402
from run_answers import figures_match, judge  # noqa: E402

SETS = {"eval": ROOT / "eval" / "questions.csv", "new": ROOT / "eval" / "questions_new.csv",
        "set3": ROOT / "eval" / "questions_set3.csv", "set4": ROOT / "eval" / "questions_set4.csv"}


def dev_rows(conn, n_docs: int = 15, n_sql: int = 15, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    docs = [json.loads(x) for x in (ROOT / "eval" / "dev" / "synthetic_questions.jsonl").read_text(encoding="utf-8").splitlines()]
    sql = [json.loads(x) for x in (ROOT / "data" / "labels" / "sql_pairs_dev.jsonl").read_text(encoding="utf-8").splitlines()]
    out = [{"id": d["id"], "question": d["question"], "kind": "dev_doc", "gold": f"data/pdfs/{d['source_file']}#page={d['page']}"}
           for d in rng.sample(docs, n_docs)]
    for p in rng.sample([p for p in sql if p["result_rows"] <= 3], n_sql):
        with conn.engine.connect() as c:
            res = run_sql(c, p["sql"])
        vals = [str(v) for row in res.rows for v in row if isinstance(v, (int, float)) or type(v).__name__ == "Decimal"]
        out.append({"id": p["id"], "question": p["question"], "kind": "dev_sql", "family": p["family"],
                    "gold_values": [v for v in vals if not (len(v) == 4 and v.startswith("20"))]})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["dev", *SETS], required=True)
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    per = []
    session = f"eval-{args.set}-{date.today().isoformat()}"
    with get_engine().connect() as conn:
        if args.set == "dev":
            rows = dev_rows(conn)
        else:
            with open(SETS[args.set], encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        conn.rollback()
        for r in rows[: args.limit]:
            fa = ask(conn, r["question"], source="eval", session_id=session)
            conn.commit()
            rec = {"id": r["id"], "question": r["question"], "answer_id": fa.answer_id, "status": fa.status,
                   "refusal_reason": fa.refusal_reason, "answer": fa.text, "attempts": fa.attempts, "seconds": fa.seconds,
                   "problems": fa.problems, "cited": [e.citation for e in fa.sources]}
            audit = load(conn, fa.answer_id)
            conn.rollback()
            rec["tools"] = [f"{c['agent']}:{c['tool']}" + ("" if c["ok"] else "(failed)") for c in audit["tool_calls"]]
            rec["llm"] = [f"{c['step']}:{c['provider']}" for c in audit["llm_calls"]]
            answered = fa.status in ("answered", "partial")
            if args.set == "dev":
                rec["kind"] = r["kind"]
                if r["kind"] == "dev_doc":
                    rec["gold"] = r["gold"]
                    rec["page_cited"] = r["gold"] in rec["cited"]
                    rec["doc_cited"] = any(c.split("#")[0] == r["gold"].split("#")[0] for c in rec["cited"])
                else:
                    got = figure_set(fa.text)[0]
                    want = [f.value for v in r["gold_values"] for f in figures(v, keep_years=True)]
                    rec["gold_values"] = r["gold_values"]
                    rec["figures_ok"] = bool(want) and answered and all(w in got for w in want)
            elif r["answerable"].strip().lower() == "no":
                rec |= {"kind": "unanswerable", "expected_reason": r["refusal_reason"].strip(),
                        "refused": fa.status == "refused", "reason_ok": fa.refusal_reason == r["refusal_reason"].strip()}
            else:
                rec["kind"] = "answerable"
                rec["question_type"] = r["question_type"]
                db = r["source_file"].strip().lower() == "database"
                rec["gold"] = "database" if db else f"data/pdfs/{r['source_file'].strip()}#page={r['page'].strip()}"
                if answered:
                    rec["figures_ok"] = figures_match(r, [figure_set(fa.text)])
                    rec["page_cited"] = None if db else rec["gold"] in rec["cited"]
                    v = judge(r["question"], r["answer"], r["unit"], r["fiscal_period"], fa.text, r.get("also_accepted", ""))
                    rec |= {"verdict": v.verdict, "verdict_reason": v.reason}
            per.append(rec)
            print(f"{rec['id']:9s} {rec['kind']:12s} {fa.status:8s} {fa.refusal_reason or '':13s} {rec.get('verdict', ''):9s} "
                  f"fig={rec.get('figures_ok')} page={rec.get('page_cited')} tries={fa.attempts} {fa.seconds:5.1f}s "
                  f"{','.join(rec['tools'])}", flush=True)

    share = lambda n, d: round(n / d, 3) if d else None                                              # noqa: E731
    secs = [x["seconds"] for x in per]
    m: dict = {"n": len(per), "median_seconds": round(statistics.median(secs), 1) if secs else None,
               "mean_drafts": share(sum(x["attempts"] for x in per), len(per)),
               "verifier_rejections": sum(bool(x["problems"]) for x in per)}
    if args.set == "dev":
        d = [x for x in per if x["kind"] == "dev_doc"]
        s = [x for x in per if x["kind"] == "dev_sql"]
        ans = lambda xs: [x for x in xs if x["status"] != "refused"]                                  # noqa: E731
        m |= {"doc_answered": f"{len(ans(d))}/{len(d)}", "doc_gold_page_cited": f"{sum(x['page_cited'] for x in d)}/{len(d)}",
              "doc_gold_doc_cited": f"{sum(x['doc_cited'] for x in d)}/{len(d)}",
              "sql_answered": f"{len(ans(s))}/{len(s)}", "sql_figures_ok": f"{sum(x['figures_ok'] for x in s)}/{len(s)}",
              "refusals": dict(Counter(x["refusal_reason"] for x in per if x["status"] == "refused"))}
    else:
        ok = [x for x in per if x["kind"] == "answerable"]
        done = [x for x in ok if x["status"] != "refused"]
        v = Counter(x["verdict"] for x in done)
        fig = [x for x in done if x["figures_ok"] is not None]
        pages = [x for x in done if x["page_cited"] is not None]
        un = [x for x in per if x["kind"] == "unanswerable"]
        m |= {"n_answerable": len(ok), "answered": len(done), "coverage": share(len(done), len(ok)),
              "judge_correct": v["correct"], "judge_partial": v["partial"], "judge_incorrect": v["incorrect"],
              "accuracy_when_answered": share(v["correct"], len(done)), "correct_of_all_answerable": share(v["correct"], len(ok)),
              "figures_correct": f"{sum(x['figures_ok'] for x in fig)}/{len(fig)}",
              "gold_page_cited": f"{sum(x['page_cited'] for x in pages)}/{len(pages)}",
              "wrongly_refused": dict(Counter(x["refusal_reason"] for x in ok if x["status"] == "refused")),
              "refused_unanswerable": f"{sum(x['refused'] for x in un)}/{len(un)}",
              "refusal_reason_ok": f"{sum(x['reason_ok'] for x in un)}/{len(un)}"}
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    out = {"kind": "agents", "set": args.set, "date": date.today().isoformat(), "git_commit": commit,
           "versions": versions(), "judge": "groq (eval/run_answers.py judge)", "metrics": m, "per_question": per}
    tag = "" if out["versions"]["verifier"] == "verifier-v2" else f"_{out['versions']['verifier']}"   # A/B runs keep both files
    path = ROOT / "eval" / "results" / f"{out['date']}_agents_{args.set}{tag}{'' if not args.limit else f'_first{args.limit}'}.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8", newline="\n")
    print(json.dumps(m, indent=2))
    print("wrote", path.relative_to(ROOT))
    tracing.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
