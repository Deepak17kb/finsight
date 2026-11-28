"""Score a retrieval configuration on eval/questions.csv.

Retrieval metrics (no LLM needed):
- recall@k   share of answerable questions whose cited page (source_file + page)
             is among the top-k chunks. Strict: a different page that happens to
             hold the same figure does not count.
- MRR@20     mean reciprocal rank of the first chunk from the cited page.
- doc@5      the cited *document* appears in the top 5 (diagnostic).
- coverage   unanswerable rows with refusal_reason = no_documents must return
             status 'no_documents' (CLAUDE.md §4), never chunks from other companies.

Company routing is taken from the row's ``symbol`` column (oracle routing): this
measures retrieval alone. The Planner's routing is scored separately in Phase 5.

The eval set is never used to choose parameters (rule 3). Every config is run once
with parameters fixed in code beforehand, and its result is reported whether it
helps or not.

Usage:  .venv\\Scripts\\python.exe eval\\run_eval.py --method dense [--note "..."]
Writes eval/results/<date>_<config>.json and updates the ablation table in README.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.db import get_engine  # noqa: E402
from finsight.rag.chunking import CHUNKER_VERSION  # noqa: E402
from finsight.rag.embed import EMBED_MODEL  # noqa: E402
from finsight.rag.retrieval import retrieve  # noqa: E402

KS = (1, 3, 5, 10, 20)
DEPTH = 20
README = ROOT / "README.md"
START, END = "<!-- ablation:start -->", "<!-- ablation:end -->"


def load_questions(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def score(conn, rows: list[dict], method: str) -> dict:
    per_q, ranks, doc_hits, lat = [], [], [], []
    coverage = []
    for r in rows:
        syms = [s.strip() for s in r["symbol"].split(";") if s.strip()]
        if r["answerable"].strip().lower() == "no":
            if r["refusal_reason"].strip() == "no_documents":
                res = retrieve(conn, r["question"], syms, k=DEPTH, method=method)
                ok = res.status == "no_documents" and not res.hits
                coverage.append(ok)
                per_q.append({"id": r["id"], "kind": "coverage", "pass": ok, "status": res.status,
                              "reasons": [n.reason for n in res.not_covered]})
            continue
        gold_path, gold_page = "data/pdfs/" + r["source_file"].strip(), int(r["page"])
        t = time.perf_counter()
        res = retrieve(conn, r["question"], syms, k=DEPTH, method=method)
        lat.append(time.perf_counter() - t)
        rank = next((i for i, h in enumerate(res.hits, 1) if h.path == gold_path and h.page == gold_page), None)
        doc_rank = next((i for i, h in enumerate(res.hits, 1) if h.path == gold_path), None)
        ranks.append(rank)
        doc_hits.append(doc_rank is not None and doc_rank <= 5)
        per_q.append({"id": r["id"], "kind": "retrieval", "question_type": r["question_type"],
                      "gold": f"{gold_path}#page={gold_page}", "rank": rank, "doc_rank": doc_rank,
                      "top5": [h.citation for h in res.hits[:5]]})
    n = len(ranks)
    m = {f"recall@{k}": round(sum(1 for x in ranks if x and x <= k) / n, 3) for k in KS}
    m["mrr@20"] = round(sum(1 / x for x in ranks if x) / n, 3)
    m["doc@5"] = round(sum(doc_hits) / n, 3)
    m["n_answerable"] = n
    m["coverage_pass"] = f"{sum(coverage)}/{len(coverage)}"
    m["median_latency_ms"] = round(1000 * sorted(lat)[len(lat) // 2], 1)
    by_type: dict[str, list] = {}
    for q in per_q:
        if q["kind"] == "retrieval":
            by_type.setdefault(q["question_type"], []).append(q["rank"])
    m["recall@5_by_type"] = {t: f"{sum(1 for x in v if x and x <= 5)}/{len(v)}" for t, v in sorted(by_type.items())}
    return {"metrics": m, "per_question": per_q}


def update_readme(config: str, m: dict, note: str) -> None:
    text = README.read_text(encoding="utf-8")
    header = ("| Config | recall@1 | recall@5 | recall@10 | recall@20 | MRR@20 | doc@5 | coverage rule | Notes |\n"
              "|---|---|---|---|---|---|---|---|---|")
    row = (f"| `{config}` | {m['recall@1']:.2f} | {m['recall@5']:.2f} | {m['recall@10']:.2f} | {m['recall@20']:.2f} "
           f"| {m['mrr@20']:.2f} | {m['doc@5']:.2f} | {m['coverage_pass']} | {note} |")
    if START not in text:
        return
    block = text[text.index(START) + len(START):text.index(END)]
    rows = [ln for ln in block.strip().splitlines() if ln.startswith("| `")]
    rows = [ln for ln in rows if not ln.startswith(f"| `{config}` ")] + [row]
    new = f"{START}\n{header}\n" + "\n".join(rows) + f"\n{END}"
    README.write_text(text[:text.index(START)] + new + text[text.index(END) + len(END):], encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", default="dense", choices=["dense", "bm25", "hybrid"])
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.csv"))
    ap.add_argument("--note", default="")
    ap.add_argument("--no-readme", action="store_true")
    args = ap.parse_args()
    config = args.method
    rows = load_questions(Path(args.questions))
    with get_engine().connect() as conn:
        out = score(conn, rows, args.method)
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                cwd=ROOT).stdout.strip()
    except OSError:
        commit = ""
    out = {"config": config, "date": date.today().isoformat(), "git_commit": commit,
           "chunker_version": CHUNKER_VERSION, "embed_model": EMBED_MODEL, "routing": "oracle (row symbol)",
           "questions_file": Path(args.questions).name, **out}
    res_dir = ROOT / "eval" / "results"
    res_dir.mkdir(exist_ok=True)
    path = res_dir / f"{out['date']}_{re.sub(r'[^A-Za-z0-9_+-]', '_', config)}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    m = out["metrics"]
    print(json.dumps(m, indent=2))
    for q in out["per_question"]:
        if q["kind"] == "retrieval":
            print(f"  {q['id']} {q['question_type']:22s} rank={q['rank']!s:5s} doc_rank={q['doc_rank']!s:5s}")
        else:
            print(f"  {q['id']} coverage {'PASS' if q['pass'] else 'FAIL'} {q['status']}")
    print(f"wrote {path.relative_to(ROOT)}")
    if not args.no_readme and Path(args.questions).resolve() == (ROOT / "eval" / "questions.csv").resolve():
        update_readme(config, m, args.note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
