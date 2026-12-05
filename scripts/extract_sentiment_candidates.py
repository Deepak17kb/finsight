"""Phase 3: pick ~300 candidate sentences for Deepak to label (positive / negative / neutral).

Sentences come from the document index (5 doc-coverage companies). Selection is deterministic
(seeded) and stratified: 30 per (company, document type). Pages cited by either eval set are
excluded, so labelled training data can never overlap the eval (rule 5). Claude never labels.

Usage: .venv\\Scripts\\python.exe scripts\\extract_sentiment_candidates.py [--per-group 30]
Writes data/labels/sentiment_todo.csv (refuses to overwrite a file that already has labels).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import re
from pathlib import Path

from sqlalchemy import text

from finsight.db import get_engine

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "labels" / "sentiment_todo.csv"
EVAL_FILES = [ROOT / "eval" / "questions.csv", ROOT / "eval" / "questions_new.csv"]
COLUMNS = ["id", "symbol", "doc_type", "fiscal_year", "fiscal_quarter", "source_file", "page", "speaker_role",
           "sentence", "label", "notes"]
# Sentences that say something about the business (direction, outlook, performance).
SIGNAL = re.compile(r"\b(grow|growth|grew|declin|increas|decreas|improv|weak|strong|margin|demand|pressure|headwind|"
                    r"tailwind|outlook|expect|guidance|momentum|slowdown|challeng|risk|robust|soft|ramp|deal|pipeline|"
                    r"attrition|recover|uncertain|optimis|cautious|impact)", re.I)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def eval_pages() -> set[tuple[str, int]]:
    pages = set()
    for f in EVAL_FILES:
        if f.exists():
            for r in csv.DictReader(open(f, encoding="utf-8-sig")):
                if r["page"].strip().isdigit():
                    pages.add((r["source_file"].replace("\\", "/"), int(r["page"])))
    return pages


def rel(path: str) -> str:
    p = path.replace("\\", "/")
    return p.split("data/pdfs/", 1)[-1]


def candidates(conn, banned: set[tuple[str, int]]) -> dict[tuple[str, str], list[dict]]:
    rows = conn.execute(text("""
        SELECT symbol, doc_type, fiscal_year, fiscal_quarter, path, page, roles, text
        FROM rag_chunks WHERE chunk_type = 'text' AND NOT injection_suspect ORDER BY chunk_id""")).mappings()
    groups: dict[tuple[str, str], list[dict]] = {}
    seen: set[str] = set()
    for r in rows:
        src = rel(r["path"])
        if (src, r["page"]) in banned:
            continue
        roles = [x for x in (r["roles"] or []) if x]
        if r["doc_type"] != "annual_report" and roles and all(x in ("moderator", "analyst") for x in roles):
            continue          # management statements only for transcripts
        for s in SPLIT.split(re.sub(r"\s+", " ", r["text"])):
            s = s.strip()
            n = len(s.split())
            if not 12 <= n <= 60 or not SIGNAL.search(s) or s.lower() in seen:
                continue
            if sum(ch.isdigit() for ch in s) > len(s) * 0.25:
                continue      # mostly figures: a table line, not a statement
            seen.add(s.lower())
            groups.setdefault((r["symbol"], r["doc_type"]), []).append(dict(
                symbol=r["symbol"], doc_type=r["doc_type"], fiscal_year=r["fiscal_year"],
                fiscal_quarter=r["fiscal_quarter"] or "", source_file=src, page=r["page"],
                speaker_role=";".join(sorted(set(roles))), sentence=s))
    return groups


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-group", type=int, default=30)
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    if OUT.exists() and any(r.get("label", "").strip() for r in csv.DictReader(open(OUT, encoding="utf-8-sig"))):
        raise SystemExit(f"{OUT} already has labels; not overwriting.")
    with get_engine().connect() as conn:
        groups = candidates(conn, eval_pages())
    rng = random.Random(a.seed)
    picked = []
    for key in sorted(groups):
        pool = groups[key]
        picked += rng.sample(pool, min(a.per_group, len(pool)))
        print(f"{key[0]:<11} {key[1]:<16} pool {len(pool):>5}  picked {min(a.per_group, len(pool))}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for r in picked:
            sid = hashlib.sha256(r["sentence"].encode()).hexdigest()[:12]
            w.writerow(r | {"id": sid, "label": "", "notes": ""})
    print(f"{len(picked)} sentences -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
