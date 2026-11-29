"""Write eval/dev/synthetic_questions.jsonl: machine-written questions for DEVELOPMENT ONLY.

Why: settings (thresholds, which retrieval rung becomes the default) must not be chosen on
eval/questions.csv (CLAUDE.md rules 3 and 5). This set exists so they never have to be.

- A local LLM reads one random passage and writes one question it answers. The gold label
  is that passage's page; no answer, figure or label is invented.
- Pages cited by eval/questions.csv are excluded (checked again by a test).
- It is NOT the eval set: never reported as an eval result, never mixed into questions.csv.

Usage:  .venv\\Scripts\\python.exe scripts\\make_dev_set.py [--n 150]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pydantic import BaseModel, Field  # noqa: E402
from sqlalchemy import text  # noqa: E402

from finsight.db import get_engine  # noqa: E402
from finsight.llm import LLMError, as_data, complete  # noqa: E402

OUT = ROOT / "eval" / "dev" / "synthetic_questions.jsonl"
SEED = 20261129
MIX = {("concall_transcript", "text"): 0.40, ("annual_report", "text"): 0.35, ("annual_report", "table"): 0.25}

_SYSTEM = """You write one question that a financial analyst could ask and that the quoted passage answers.
Rules:
- The question must be answerable from the passage alone and be specific enough that few other pages would answer it.
- Name the company and the fiscal period given above the passage.
- Use your own words: do not copy phrases of more than three words from the passage, and do not put any figure \
from the passage in the question.
- Ask about business or financial content. If the passage is only legal boilerplate, names, signatures, a table of \
contents or a greeting, set usable to false."""


class DevQuestion(BaseModel):
    usable: bool = Field(description="false if the passage has no business or financial content")
    question: str


def _copied(question: str, passage: str, n: int = 6) -> bool:
    q = re.findall(r"[a-z0-9]+", question.lower())
    p = " ".join(re.findall(r"[a-z0-9]+", passage.lower()))
    return any(" ".join(q[i:i + n]) in p for i in range(len(q) - n + 1))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=150)
    args = ap.parse_args()
    with open(ROOT / "eval" / "questions.csv", encoding="utf-8-sig", newline="") as f:
        gold = {(r["source_file"], int(r["page"])) for r in csv.DictReader(f) if r["answerable"] == "yes"}
    rng = random.Random(SEED)
    with get_engine().connect() as c:
        rows = c.execute(text("""
            SELECT r.chunk_id, r.symbol, co.name, r.doc_type, r.chunk_type, r.fiscal_year, r.fiscal_quarter, r.path, r.page,
                   r.roles, r.context, r.text
            FROM rag_chunks r JOIN companies co ON co.symbol = r.symbol
            WHERE r.n_tokens >= 100 AND NOT r.injection_suspect ORDER BY r.path, r.ord""")).all()
    pools: dict[tuple, list] = {}
    for r in rows:
        src = r.path.removeprefix("data/pdfs/")
        if (src, r.page) in gold:
            continue
        if r.doc_type == "concall_transcript" and "management" not in (r.roles or []):
            continue
        pools.setdefault((r.doc_type, r.chunk_type), []).append(r)
    out: list[dict] = []
    for key, share in MIX.items():
        pool = pools[key]
        rng.shuffle(pool)
        want, used_pages = round(args.n * share), set()
        got = 0
        for r in pool:
            if got >= want:
                break
            if (r.path, r.page) in used_pages:
                continue
            period = f"FY{r.fiscal_year} annual report" if r.doc_type == "annual_report" else f"Q{r.fiscal_quarter} FY{r.fiscal_year} earnings call"
            try:
                q, _ = complete(DevQuestion, _SYSTEM, f"Company: {r.name}\nDocument: {period}\n{as_data('passage', r.text)}",
                                provider="ollama", max_tokens=300)
            except (LLMError, OSError) as e:
                print("skip", r.chunk_id, type(e).__name__)
                continue
            question = re.sub(r"\s+", " ", q.question).strip()
            if not q.usable or len(question.split()) < 7 or _copied(question, r.text):
                continue
            used_pages.add((r.path, r.page))
            got += 1
            out.append({"id": f"D{len(out) + 1:03d}", "question": question, "symbol": r.symbol, "doc_type": r.doc_type,
                        "chunk_type": r.chunk_type, "source_file": r.path.removeprefix("data/pdfs/"), "page": r.page})
            if len(out) % 10 == 0:
                print(len(out), question[:110], flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out), encoding="utf-8", newline="\n")
    print(f"wrote {len(out)} development questions to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
