"""Text-to-SQL execution accuracy (Phase 3): base model vs fine-tuned vs hosted.

Sets:
  dev   data/labels/sql_pairs_dev.jsonl (machine-written, held-out phrasings). Strict: the result equals the gold
        SQL's result (finsight.quant.sql.same_result: same rows, order and names ignored). Lenient: the gold rows'
        answer columns are in the result (ANSWER_COLS; unit and context columns such as dates may be left out, extra
        columns are allowed), since only the fine-tune learns the gold SQL's output conventions. Choose settings here.
  eval  rows of eval/questions*.csv with source_file = database (Deepak's questions): correct when the headline
        figure of the reference answer (or of also_accepted) is within 0.5% of a number in the result.
        Scored once per model; never tuned on.

Models: ollama:<name> (e.g. ollama:qwen3:4b, ollama:finsight-sql), gemini, groq.
Usage:  .venv\\Scripts\\python.exe eval\\run_sql_eval.py --set dev --model ollama:qwen3:4b [--limit 20]
        .venv\\Scripts\\python.exe eval\\run_sql_eval.py --rescore eval\\results\\<file>.json   (no model calls)
Writes eval/results/<date>_sql_<set>_<model>.json (--rescore rewrites the given file).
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
from finsight.quant.sql import SQLResult, UnsafeSQL, contains_result, run_sql, same_result  # noqa: E402
from finsight.quant.text2sql import MAX_TOKENS, generate_sql  # noqa: E402
from finsight.rag.figures import figures  # noqa: E402

DEV = ROOT / "data" / "labels" / "sql_pairs_dev.jsonl"
EVAL_FILES = [ROOT / "eval" / "questions.csv", ROOT / "eval" / "questions_new.csv"]


# Lenient dev scoring: the gold columns that answer the question; the rest is context a model may leave out.
# Each family lists alternatives (any one is enough). Families not listed need every gold column. `unit` is always
# optional and extra predicted columns are always allowed (contains_result). Written 2026-12-08 after reading
# Gemini's dev failures and before any fine-tuned model was scored; applied identically to every model.
ANSWER_COLS: dict[str, list[tuple[str, ...]]] = {
    "fy_from_quarters": [("total",)],                         # the quarter count is a check, not the answer
    "best_quarter": [("fiscal_year", "fiscal_quarter"), ("value",)],    # "which quarter" or "peak PAT?"
    "close_on_date": [("close",)], "latest_close": [("close",)],          # the trading date is context
    "promoter_latest": [("promoter_pct",)],
    "auditor": [("auditor_firm",)],                           # the opinion is context
    "rank_segment": [("symbol",)], "loss_makers": [("symbol",)], "fastest_growth": [("symbol",)],
    "segment_members": [("symbol",), ("name",)],
}


def answer_match(family: str, gold: SQLResult, pred: SQLResult) -> bool:
    for cols in ANSWER_COLS.get(family, [tuple(gold.columns)]):
        idx = [gold.columns.index(c) for c in cols if c in gold.columns]
        proj = SQLResult([gold.columns[i] for i in idx], [tuple(r[i] for i in idx) for r in gold.rows], gold.truncated)
        if idx and contains_result(proj, pred):
            return True
    return False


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


def score(conn, set_name: str, r: dict, sql: str) -> tuple[str, bool, bool]:
    """(status, strict, lenient). dev: strict = same_result vs the gold SQL's rows; lenient = answer_match (the
    answer columns of the gold rows are in the result). eval: both = the headline figure is in the result."""
    try:
        got = run_sql(conn, sql)
    except UnsafeSQL as e:
        return f"unsafe: {e}", False, False
    except Exception as e:                                        # noqa: BLE001 - invalid SQL is a scored outcome
        return f"error: {type(e).__name__}: {str(e).splitlines()[0][:160]}", False, False
    if set_name == "dev":
        gold = run_sql(conn, r["sql"])
        return "ok", same_result(gold, got), answer_match(r["family"], gold, got)
    ok = headline_match(r["answer"], got) or headline_match(r["also_accepted"], got)
    return "ok", ok, ok


def summarise(per: list[dict], meta: dict) -> dict:
    by_fam = defaultdict(list)
    for p in per:
        by_fam[p["family"]].append(p["correct"])
    n = max(1, len(per))
    return {**meta, "n": len(per),
            "execution_accuracy": round(sum(p["correct"] for p in per) / n, 3),
            "execution_accuracy_lenient": round(sum(p["correct_lenient"] for p in per) / n, 3),
            "valid_sql_rate": round(sum(p["status"] == "ok" for p in per) / n, 3),
            "errors": dict(Counter(p["status"].split(":")[0] for p in per if p["status"] != "ok")),
            "median_seconds": sorted(p["seconds"] for p in per)[len(per) // 2] if per else None,
            "by_family": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_fam.items())},
            "per_question": per}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["dev", "eval"], default="dev")
    ap.add_argument("--model", default="ollama:qwen3:4b")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--rescore", type=Path, help="re-score the SQL stored in a results file (no model calls)")
    a = ap.parse_args()
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if a.rescore:
        old = json.loads(a.rescore.read_text(encoding="utf-8"))
        a.set, a.model = old["set"], old["model"]
        rows = {r["id"]: r for r in load_set(a.set, None)}
    else:
        rows = {r["id"]: r for r in load_set(a.set, a.limit)}
    provider, _, model = a.model.partition(":")
    per = []
    with get_engine().connect() as conn:
        todo = old["per_question"] if a.rescore else list(rows.values())
        for i, item in enumerate(todo, 1):
            r = rows[item["id"]]
            if a.rescore:
                sql, secs = item["sql"], item["seconds"]
            else:
                sql, secs = generate_sql(r["question"], provider, model or None)
            status, ok, ok_len = score(conn, a.set, r, sql)
            per.append({"id": r["id"], "family": r["family"], "question": r["question"], "sql": sql,
                        "status": status, "correct": ok, "correct_lenient": ok_len, "seconds": secs})
            if i % 10 == 0 and not a.rescore:
                print(f"{i}/{len(todo)}  accuracy so far {sum(p['correct'] for p in per) / len(per):.3f} "
                      f"(lenient {sum(p['correct_lenient'] for p in per) / len(per):.3f})", flush=True)
    meta = {"date": str(date.today()), "commit": commit, "set": a.set, "model": a.model,
            "max_tokens": old.get("max_tokens", 400) if a.rescore else MAX_TOKENS}
    if a.rescore:
        meta["rescored_from"] = {"date": old["date"], "commit": old["commit"]}
    res = summarise(per, meta)
    print(json.dumps({k: res[k] for k in ("set", "model", "n", "execution_accuracy", "execution_accuracy_lenient",
                                          "valid_sql_rate", "errors", "median_seconds", "max_tokens")}, indent=2))
    tag = re.sub(r"[^A-Za-z0-9.]+", "-", a.model).strip("-")
    out = a.rescore or (ROOT / "eval" / "results" /
                        f"{date.today()}_sql_{a.set}_{tag}{'_limit' + str(a.limit) if a.limit else ''}.json")
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("wrote", out.relative_to(ROOT) if out.is_absolute() else out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
