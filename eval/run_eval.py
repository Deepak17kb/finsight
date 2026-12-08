"""Score retrieval configurations on eval/questions.csv.

Headline metric (strict)
- recall@k   share of answerable questions whose cited page (source_file + page) is
             among the top-k chunks. Another page holding the same figure does not count.
- MRR@20     mean reciprocal rank of the first chunk from the cited page.

Supporting metrics
- figures@k  (soft) share of questions for which every checkable figure of the answer is
             somewhere in the top-k chunks, whatever page they come from. Worked out
             mechanically: checkable figures are those in the `answer` column that also
             occur on the cited page. Answers without such a figure are not scored, and a
             figure can match by coincidence, so read it as an upper bound.
- doc@5      the cited document is in the top 5.
- coverage   no_documents questions return 'no_documents' (CLAUDE.md §4).
- ci95       Wilson 95% interval for recall@5: with 25 questions it is wide, and
             differences inside it are noise.

Company routing is taken from the row's ``symbol`` column (oracle routing): this
measures retrieval alone. The Planner's routing is scored separately in Phase 5.

The eval set is never used to choose parameters (rule 3). Settings are fixed in code,
or chosen on eval/dev/, before a configuration is scored here, and every result is
reported whether it helps or not.

Usage:  .venv\\Scripts\\python.exe eval\\run_eval.py --config hybrid [--note "..."]
        .venv\\Scripts\\python.exe eval\\run_eval.py --all
Writes eval/results/<date>_<config>.json and updates the ablation table in README.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text as sql  # noqa: E402

from finsight.db import get_engine  # noqa: E402
from finsight.rag.chunking import CHUNKER_VERSION  # noqa: E402
from finsight.rag.embed import BASE_EMBED_MODEL, EMBED_MODEL  # noqa: E402
from finsight.rag.figures import figure_set, figures, found  # noqa: E402
from finsight.rag.pipeline import CONFIGS, RagConfig, run  # noqa: E402
from finsight.rag.rerank import BASE_RERANK_MODEL, RERANK_MODEL  # noqa: E402

KS = (1, 3, 5, 10, 20)
DEPTH = 20
README = ROOT / "README.md"
START, END = "<!-- ablation:start -->", "<!-- ablation:end -->"
NOTES = {
    "dense": "bge-small",
    "bm25": "Okapi BM25 (k1 = 1.2, b = 0.75)",
    "hybrid": "dense + BM25, RRF k = 60",
    "hybrid+rerank": "bge-reranker-base over the top 50",
    "hybrid+rerank+rewrite": "+ 3 local-LLM rewrites, one search per company",
    "hybrid+rerank+rewrite+corrective": "+ second search when the best passage scores low",
}


def load_questions(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = hits / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return round((mid - half) / (1 + z * z / n), 2), round((mid + half) / (1 + z * z / n), 2)


def checkable_figures(conn, row: dict) -> list:
    """Figures of the answer that also occur on the cited page (so they can be retrieved, not derived)."""
    page_text = "\n".join(r[0] for r in conn.execute(sql("SELECT text FROM rag_chunks WHERE path = :p AND page = :g"), {
        "p": "data/pdfs/" + row["source_file"].strip(), "g": int(row["page"])}))
    every, marked = figure_set(page_text)
    number = row["answer_type"].strip() == "number"
    out = []
    for f in figures(row["answer"]):
        if (f.strong or number) and found(f, [(every, marked)]) and f not in out:
            out.append(f)
    return out


def score(conn, rows: list[dict], config: RagConfig) -> dict:
    per_q, lat, coverage = [], [], []
    for r in rows:
        syms = [s.strip() for s in r["symbol"].split(";") if s.strip()]
        if r["answerable"].strip().lower() == "no":
            if r["refusal_reason"].strip() == "no_documents":
                res = run(conn, r["question"], syms, config, k=DEPTH)
                ok = res.status == "no_documents" and not res.hits
                coverage.append(ok)
                per_q.append({"id": r["id"], "kind": "coverage", "pass": ok, "status": res.status,
                              "reasons": [n.reason for n in res.not_covered]})
            continue
        if r["source_file"].strip().lower() == "database":
            continue                    # answered from XBRL facts (Quant Agent, Phase 5): nothing to retrieve
        if "/results/" in r["source_file"].replace("\\", "/"):
            continue                    # results filings / earnings releases are not in the RAG index (chunking.py)
        gold_path, gold_page = "data/pdfs/" + r["source_file"].strip(), int(r["page"])
        figs = checkable_figures(conn, r)
        t = time.perf_counter()
        res = run(conn, r["question"], syms, config, k=DEPTH)
        lat.append(time.perf_counter() - t)
        sets = [figure_set(h.text) for h in res.hits]
        need = None                                  # smallest k whose chunks hold every checkable figure
        if figs:
            need = next((i for i in range(1, len(sets) + 1) if all(found(f, sets[:i]) for f in figs)), 0)
        per_q.append({
            "id": r["id"], "kind": "retrieval", "question_type": r["question_type"],
            "gold": f"{gold_path}#page={gold_page}",
            "rank": next((i for i, h in enumerate(res.hits, 1) if h.path == gold_path and h.page == gold_page), None),
            "doc_rank": next((i for i, h in enumerate(res.hits, 1) if h.path == gold_path), None),
            "figures": [str(f.value) for f in figs], "figures_rank": need,
            "top_score": round(res.top_score, 3) if res.top_score is not None else None,
            "corrected": res.corrected, "confidence": res.confidence, "queries": res.queries,
            "top5": [h.citation for h in res.hits[:5]]})
    q = [x for x in per_q if x["kind"] == "retrieval"]
    n = len(q)
    fq = [x for x in q if x["figures"]]
    at = lambda k: sum(1 for x in q if x["rank"] and x["rank"] <= k)      # noqa: E731
    m: dict = {f"recall@{k}": round(at(k) / n, 3) for k in KS}
    m["recall@5_ci95"] = wilson(at(5), n)
    m["mrr@20"] = round(sum(1 / x["rank"] for x in q if x["rank"]) / n, 3)
    for k in (5, 10, 20):
        m[f"figures@{k}"] = round(sum(1 for x in fq if x["figures_rank"] and x["figures_rank"] <= k) / max(1, len(fq)), 3)
    m["n_figures"] = len(fq)
    m["doc@5"] = round(sum(1 for x in q if x["doc_rank"] and x["doc_rank"] <= 5) / n, 3)
    m["n_answerable"] = n
    m["coverage_pass"] = f"{sum(coverage)}/{len(coverage)}"
    m["median_latency_ms"] = round(1000 * sorted(lat)[len(lat) // 2], 1)
    by_type: dict[str, list] = {}
    for x in q:
        by_type.setdefault(x["question_type"], []).append(x["rank"])
    m["recall@5_by_type"] = {t: f"{sum(1 for v in vs if v and v <= 5)}/{len(vs)}" for t, vs in sorted(by_type.items())}
    return {"metrics": m, "per_question": per_q}


def update_readme(config: str, m: dict, note: str) -> None:
    text = README.read_text(encoding="utf-8")
    if START not in text:
        return
    header = ("| Config | recall@1 | recall@5 (95% CI) | recall@10 | recall@20 | MRR@20 | figures@5 | figures@10 | doc@5 "
              "| no-documents rule | median ms | Notes |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
    lo, hi = m["recall@5_ci95"]
    row = (f"| `{config}` | {m['recall@1']:.2f} | **{m['recall@5']:.2f}** ({lo:.2f}–{hi:.2f}) | {m['recall@10']:.2f} "
           f"| {m['recall@20']:.2f} | {m['mrr@20']:.2f} | {m['figures@5']:.2f} | {m['figures@10']:.2f} | {m['doc@5']:.2f} "
           f"| {m['coverage_pass']} | {m['median_latency_ms']:.0f} | {note} |")
    block = text[text.index(START) + len(START):text.index(END)]
    rows = {ln.split("`")[1]: ln for ln in block.strip().splitlines() if ln.startswith("| `")}
    rows[config] = row
    order = [c for c in CONFIGS if c in rows]
    new = f"{START}\n{header}\n" + "\n".join(rows[c] for c in order) + f"\n{END}"
    README.write_text(text[:text.index(START)] + new + text[text.index(END) + len(END):], encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", choices=list(CONFIGS), default="hybrid")
    ap.add_argument("--all", action="store_true", help="every rung of the ladder, in order")
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.csv"))
    ap.add_argument("--note", default="")
    ap.add_argument("--no-readme", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    rows = load_questions(Path(args.questions))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    for name in (list(CONFIGS) if args.all else [args.config]):
        with get_engine().connect() as conn:
            out = score(conn, rows, CONFIGS[name])
        out = {"config": CONFIGS[name].model_dump(), "date": date.today().isoformat(), "git_commit": commit,
               "chunker_version": CHUNKER_VERSION, "embed_model": EMBED_MODEL, "rerank_model": RERANK_MODEL, "routing": "oracle (row symbol)",
               "questions_file": Path(args.questions).name, **out}
        res_dir = ROOT / "eval" / "results"
        res_dir.mkdir(exist_ok=True)
        qtag = "" if Path(args.questions).name == "questions.csv" else "_" + Path(args.questions).stem
        etag = "" if EMBED_MODEL == BASE_EMBED_MODEL else "_" + Path(EMBED_MODEL).name
        etag += "" if RERANK_MODEL == BASE_RERANK_MODEL else "_" + Path(RERANK_MODEL).name
        path = res_dir / f"{out['date']}_{re.sub(r'[^A-Za-z0-9_+-]', '_', name)}_chunker{CHUNKER_VERSION}{qtag}{etag}.json"
        path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
        m = out["metrics"]
        print(f"== {name}: " + ", ".join(f"{k}={v}" for k, v in m.items() if k != "recall@5_by_type"))
        print(f"   recall@5 by type: {m['recall@5_by_type']}")
        if not args.quiet:
            for x in out["per_question"]:
                if x["kind"] == "retrieval":
                    print(f"   {x['id']} {x['question_type']:22s} rank={x['rank']!s:5s} figures_rank={x['figures_rank']!s:5s} "
                          f"doc_rank={x['doc_rank']!s:5s} top={x['top_score']} {'corrected' if x['corrected'] else ''}")
                else:
                    print(f"   {x['id']} coverage {'PASS' if x['pass'] else 'FAIL'} {x['status']}")
        print(f"   wrote {path.relative_to(ROOT)}")
        if not args.no_readme and Path(args.questions).resolve() == (ROOT / "eval" / "questions.csv").resolve():
            update_readme(name, m, args.note or NOTES.get(name, ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
