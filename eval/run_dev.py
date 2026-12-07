"""Score the retrieval ladder on the synthetic DEVELOPMENT set (see eval/dev/README.md).

Used to choose settings. Its numbers are never eval results.

Usage:  .venv\\Scripts\\python.exe eval\\run_dev.py [--configs hybrid hybrid+rerank ...] [--negatives]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.db import get_engine  # noqa: E402
from finsight.rag.embed import BASE_EMBED_MODEL, EMBED_MODEL  # noqa: E402
from finsight.rag.pipeline import CONFIGS, run  # noqa: E402
from finsight.rag.rerank import BASE_RERANK_MODEL, RERANK_MODEL  # noqa: E402

DEV = ROOT / "eval" / "dev" / "synthetic_questions.jsonl"
OUT = ROOT / "eval" / "dev" / "results.json"
# Results with a fine-tuned embedder/reranker are stored under "<config>@<model dir>", next to the base ones.
TAG = "".join("@" + Path(m).name for m, b in ((EMBED_MODEL, BASE_EMBED_MODEL), (RERANK_MODEL, BASE_RERANK_MODEL))
              if m != b)


def load() -> list[dict]:
    return [json.loads(x) for x in DEV.read_text(encoding="utf-8").splitlines()]


def score(conn, rows: list[dict], name: str) -> dict:
    per, lat = [], []
    for r in rows:
        t = time.perf_counter()
        res = run(conn, r["question"], [r["symbol"]], CONFIGS[name], k=20)
        lat.append(time.perf_counter() - t)
        path = "data/pdfs/" + r["source_file"]
        rank = next((i for i, h in enumerate(res.hits, 1) if h.path == path and h.page == r["page"]), None)
        per.append({"id": r["id"], "kind": f"{r['doc_type']}/{r['chunk_type']}", "rank": rank, "top": res.top_score,
                    "corrected": res.corrected, "confidence": res.confidence})
    n = len(per)
    at = lambda k, xs: sum(1 for x in xs if x["rank"] and x["rank"] <= k) / max(1, len(xs))      # noqa: E731
    kinds = sorted({x["kind"] for x in per})
    return {"config": name, "n": n, **{f"recall@{k}": round(at(k, per), 3) for k in (1, 3, 5, 10, 20)},
            "mrr@20": round(sum(1 / x["rank"] for x in per if x["rank"]) / n, 3),
            "recall@5_by_kind": {k: round(at(5, [x for x in per if x["kind"] == k]), 3) for k in kinds},
            "median_ms": round(1000 * sorted(lat)[n // 2]), "per_question": per}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS))
    ap.add_argument("--negatives", action="store_true",
                    help="also ask each question of another company's documents, to see how unanswerable questions score")
    args = ap.parse_args()
    rows = load()
    saved = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    with get_engine().connect() as conn:
        for name in args.configs:
            m = score(conn, rows, name)
            m["embed_model"], m["rerank_model"] = EMBED_MODEL, RERANK_MODEL
            saved[name + TAG] = m
            print({k: v for k, v in m.items() if k != "per_question"}, flush=True)
            OUT.write_text(json.dumps(saved, indent=1), encoding="utf-8", newline="\n")
        if args.negatives:
            order = ["TCS", "INFY", "HCLTECH", "PERSISTENT", "PAYTM"]
            neg = []
            for r in rows:
                other = order[(order.index(r["symbol"]) + 2) % 5]
                res = run(conn, r["question"], [other], CONFIGS["hybrid+rerank"], k=1)
                neg.append(res.top_score or 0.0)
            saved["negatives_top_score" + TAG] = [round(x, 4) for x in neg]
            OUT.write_text(json.dumps(saved, indent=1), encoding="utf-8", newline="\n")
            pos = sorted(x["top"] for x in saved["hybrid+rerank" + TAG]["per_question"])
            neg.sort()
            q = lambda xs, p: round(xs[min(len(xs) - 1, int(p * len(xs)))], 3)                    # noqa: E731
            print("top score, right company :", {p: q(pos, p) for p in (0.02, 0.05, 0.1, 0.25, 0.5, 0.75)})
            print("top score, wrong company :", {p: q(neg, p) for p in (0.25, 0.5, 0.75, 0.9, 0.95, 0.98)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
