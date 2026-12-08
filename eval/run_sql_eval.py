"""Text-to-SQL execution accuracy (Phase 3): base model vs fine-tuned vs hosted.

Sets:
  dev   data/labels/sql_pairs_dev.jsonl (machine-written, held-out phrasings): a prediction is correct when its
        result equals the gold SQL's result (finsight.quant.sql.same_result: same rows, order and names ignored).
        Choose settings here.
  eval  rows of eval/questions*.csv with source_file = database (Deepak's questions): correct when the headline
        figure of the reference answer (or of also_accepted) is within 0.5% of a number in the result.
        Scored once per model; never tuned on.

Models: ollama:<name> (e.g. ollama:qwen3:4b, ollama:finsight-sql), gemini, groq.
Usage:  .venv\\Scripts\\python.exe eval\\run_sql_eval.py --set dev --model ollama:qwen3:4b [--limit 20]
Writes eval/results/<date>_sql_<set>_<model>.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.db import get_engine  # noqa: E402
from finsight.quant.sql import SQLResult, UnsafeSQL, run_sql, same_result  # noqa: E402
from finsight.quant.text2sql import generate_sql  # noqa: E402
from finsight.rag.figures import figures  # noqa: E402

DEV = ROOT / "data" / "labels" / "sql_pairs_dev.jsonl"
EVAL_FILES = [ROOT / "eval" / "questions.csv", ROOT / "eval" / "questions_new.csv"]


def numbers_in(res: SQLResult) -> list[Decimal]:
    out = []
    for row in res.rows:
        for v in row:
            try:
                out.append(Decimal(str(v)))
            except Exception:                                    # noqa: BLE001 - text cells
                continue
    return out


def headline_match(answer: str, res: SQLResult, rel: float = 0.005) -> bool:
    figs = figures(answer or "")
    if not figs:
        return False
    target = figs[0].value
    return any(abs(n - target) <= abs(target) * Decimal(str(rel)) for n in numbers_in(res))


def load_set(name: str, limit: int | None) -> list[dict]:
    if name == "dev":
        rows = [json.loads(line) for line in DEV.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        rows = [{"id": r["id"], "family": "eval", "question": r["question"], "answer": r["answer"],
                 "also_accepted": r.get("also_accepted", "")}
                for f in EVAL_FILES for r in csv.DictReader(open(f, encoding="utf-8")) if r["source_file"] == "database"]
    return rows[:limit] if limit else rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["dev", "eval"], default="dev")
    ap.add_argument("--model", default="ollama:qwen3:4b")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    provider, _, model = a.model.partition(":")
    rows = load_set(a.set, a.limit)
    per = []
    with get_engine().connect() as conn:
        for i, r in enumerate(rows, 1):
            sql, secs = generate_sql(r["question"], provider, model or None)
            status, ok = "ok", False
            try:
                got = run_sql(conn, sql)
            except UnsafeSQL as e:
                status, got = f"unsafe: {e}", None
            except Exception as e:                                # noqa: BLE001 - invalid SQL is a scored outcome
                status, got = f"error: {type(e).__name__}: {str(e).splitlines()[0][:160]}", None
            if got is not None:
                if a.set == "dev":
                    ok = same_result(run_sql(conn, r["sql"]), got)
                else:
                    ok = headline_match(r["answer"], got) or headline_match(r["also_accepted"], got)
            per.append({"id": r["id"], "family": r["family"], "question": r["question"], "sql": sql,
                        "status": status, "correct": ok, "seconds": secs})
            if i % 10 == 0:
                print(f"{i}/{len(rows)}  accuracy so far {sum(p['correct'] for p in per) / len(per):.3f}", flush=True)
    by_fam = defaultdict(list)
    for p in per:
        by_fam[p["family"]].append(p["correct"])
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "set": a.set, "model": a.model, "n": len(per),
           "execution_accuracy": round(sum(p["correct"] for p in per) / max(1, len(per)), 3),
           "valid_sql_rate": round(sum(p["status"] == "ok" for p in per) / max(1, len(per)), 3),
           "errors": dict(Counter(p["status"].split(":")[0] for p in per if p["status"] != "ok")),
           "median_seconds": sorted(p["seconds"] for p in per)[len(per) // 2] if per else None,
           "by_family": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_fam.items())},
           "per_question": per}
    print(json.dumps({k: res[k] for k in ("set", "model", "n", "execution_accuracy", "valid_sql_rate", "errors",
                                          "median_seconds")}, indent=2))
    tag = re.sub(r"[^A-Za-z0-9.]+", "-", a.model).strip("-")
    out = ROOT / "eval" / "results" / f"{date.today()}_sql_{a.set}_{tag}{'_limit' + str(a.limit) if a.limit else ''}.json"
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("wrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
