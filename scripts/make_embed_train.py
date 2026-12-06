"""Phase 3: synthetic (question -> passage) pairs for fine-tuning the bge-small embedder.

Same generator as the development set (scripts/make_dev_set.py): the local qwen3:4b (Apache-2.0,
so its outputs may be used for training; Gemini/Groq outputs may not, see docs/licences.md) reads
one passage and writes one question that passage answers (Qwen3's "/no_think" switch: same prompt,
no reasoning trace, about 2x faster). No answer, figure or label is invented:
the "label" is simply the passage the question was written from.

Excluded, so training never touches what is measured (rule 5; checked again by a test):
  - every page cited by eval/questions.csv and eval/questions_new.csv, and the pages either side;
  - every page of the development set (eval/dev/synthetic_questions.jsonl), used to choose epochs.

Usage: .venv\\Scripts\\python.exe scripts\\make_embed_train.py [--n 1000]
Writes data/labels/embed_pairs.jsonl (appends; re-runs skip chunks already used).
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
sys.path.insert(0, str(ROOT / "scripts"))

from sqlalchemy import text  # noqa: E402

from finsight.db import get_engine  # noqa: E402
from finsight.llm import LLMError, as_data, complete  # noqa: E402
from make_dev_set import _SYSTEM, MIX, DevQuestion, _copied  # noqa: E402

OUT = ROOT / "data" / "labels" / "embed_pairs.jsonl"
SEED = 20261206


def excluded_pages() -> set[tuple[str, int]]:
    """(source_file, page) pairs training may not use: eval pages +-1 and every dev-set page."""
    out: set[tuple[str, int]] = set()
    for f in ("questions.csv", "questions_new.csv"):
        p = ROOT / "eval" / f
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8-sig")):
                if r["page"].strip().isdigit():
                    pg = int(r["page"])
                    out |= {(r["source_file"], pg + d) for d in (-1, 0, 1)}
    dev = ROOT / "eval" / "dev" / "synthetic_questions.jsonl"
    for line in dev.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out.add((r["source_file"], r["page"]))
    return out


def load_done(path: Path = OUT) -> list[dict]:
    """Pairs already written. A run killed mid-write can leave a half line at the end: drop it (and
    truncate the file to the last complete line) so the next run resumes cleanly, without duplicates."""
    if not path.exists():
        return []
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if lines and not raw.endswith("\n"):          # complete or not, the next append must start on a new line
        try:
            json.loads(lines[-1])
        except json.JSONDecodeError:
            print("dropping a half-written last line from an interrupted run")
            lines = lines[:-1]
        path.write_text("".join(x + "\n" for x in lines), encoding="utf-8", newline="\n")
    return [json.loads(x) for x in lines]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    args = ap.parse_args()
    banned = excluded_pages()
    done = load_done()
    used = {d["chunk_id"] for d in done}
    rng = random.Random(SEED)
    with get_engine().connect() as c:
        rows = c.execute(text("""
            SELECT r.chunk_id, r.symbol, co.name, r.doc_type, r.chunk_type, r.fiscal_year, r.fiscal_quarter, r.path,
                   r.page, r.roles, r.context, r.text, r.doc_sha256
            FROM rag_chunks r JOIN companies co ON co.symbol = r.symbol
            WHERE r.n_tokens >= 100 AND NOT r.injection_suspect ORDER BY r.path, r.ord""")).all()
    pools: dict[tuple, list] = {}
    for r in rows:
        src = r.path.removeprefix("data/pdfs/")
        if (src, r.page) in banned or r.chunk_id in used:
            continue
        if r.doc_type == "concall_transcript" and "management" not in (r.roles or []):
            continue
        pools.setdefault((r.doc_type, r.chunk_type), []).append(r)
    new = 0
    with open(OUT, "a", encoding="utf-8", newline="\n") as f:
        for key, share in MIX.items():
            pool = pools[key]
            rng.shuffle(pool)
            want = round(args.n * share) - sum(1 for d in done if (d["doc_type"], d["chunk_type"]) == key)
            got = 0
            for r in pool:
                if got >= want:
                    break
                period = (f"FY{r.fiscal_year} annual report" if r.doc_type == "annual_report"
                          else f"Q{r.fiscal_quarter} FY{r.fiscal_year} earnings call")
                try:
                    q, _ = complete(DevQuestion, _SYSTEM, f"Company: {r.name}\nDocument: {period}\n{as_data('passage', r.text)}\n/no_think",
                                    provider="ollama", max_tokens=300)
                except (LLMError, OSError) as e:
                    print("skip", r.chunk_id, type(e).__name__)
                    continue
                question = re.sub(r"\s+", " ", q.question).strip()
                if not q.usable or len(question.split()) < 7 or _copied(question, r.text):
                    continue
                got += 1
                new += 1
                f.write(json.dumps({"chunk_id": r.chunk_id, "question": question, "symbol": r.symbol,
                                    "doc_type": r.doc_type, "chunk_type": r.chunk_type,
                                    "source_file": r.path.removeprefix("data/pdfs/"), "page": r.page,
                                    "doc_sha256": r.doc_sha256}, ensure_ascii=False) + "\n")
                f.flush()
                if new % 25 == 0:
                    print(new, question[:100], flush=True)
    print(f"wrote {new} new pairs ({len(done) + new} total) to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
