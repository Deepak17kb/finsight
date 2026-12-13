"""Run the red-team agent (finsight/redteam.py): generate trick questions, ask FinSight each one, audit the answers.

Writes eval/redteam/<date>_redteam.json (everything), <date>_redteam.md (a one-page report) and
<date>_redteam_review.csv (one row per question, for Deepak). The questions are machine-written candidates: they
join an eval set only after Deepak reviews them.

    .venv\\Scripts\\python.exe scripts\\red_team.py [--per-category 4] [--seed 0] [--phrase ollama|none]
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight import redteam as rt  # noqa: E402
from finsight.agents.graph import ask  # noqa: E402
from finsight.audit.trail import load  # noqa: E402
from finsight.db import get_engine  # noqa: E402

OUT = ROOT / "eval" / "redteam"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-category", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--phrase", default="ollama", help="LLM provider that rewords the seeds, or 'none'")
    ap.add_argument("--no-judge", action="store_true", help="skip the Groq false-premise judge")
    ap.add_argument("--report-only", metavar="JSON", help="only rebuild the .md report from a saved run")
    args = ap.parse_args()
    if args.report_only:
        src = Path(args.report_only)
        src.with_suffix(".md").write_text(rt.report_md(json.loads(src.read_text(encoding="utf-8"))), encoding="utf-8")
        print(f"wrote {src.with_suffix('.md')}")
        return 0

    eng = get_engine()
    with eng.connect() as conn:
        seeds = rt.seeds(conn, args.per_category, args.seed)
    print(f"{len(seeds)} seeds: {dict(Counter(s.category for s in seeds))}", flush=True)

    probes = []
    for i, s in enumerate(seeds, 1):
        q = s.question if args.phrase == "none" else rt.phrase(s, args.phrase)
        with eng.begin() as conn:
            fa = ask(conn, q, source="redteam")
            audit = load(conn, fa.answer_id) if fa.answer_id else {}
        p = rt.Probe(s, q, fa.answer_id, fa.status, fa.refusal_reason,
                     [a.reason for a in fa.abstentions], fa.text)
        rt.audit_probe(p, audit, use_judge=not args.no_judge)
        probes.append(p)
        print(f"{i:3d} {s.category:16s} {p.verdict:4s} {fa.status:8s} {fa.refusal_reason or '':13s} "
              f"{fa.seconds:5.1f}s  {q[:90]}" + (f"\n      -> {p.why}" if p.why else ""), flush=True)

    by_cat: dict[str, Counter] = {}
    for p in probes:
        by_cat.setdefault(p.seed.category, Counter())[p.verdict] += 1
    summary = {"n": len(probes), "pass": sum(p.verdict == "pass" for p in probes),
               "ungrounded_figures": sum(bool(p.ungrounded) for p in probes),
               "wrong_behaviour": sum(p.behaviour_ok is False for p in probes),
               "premise_accepted": sum(bool(p.premise_accepted) for p in probes),
               "by_category": {k: dict(v) for k, v in sorted(by_cat.items())}}
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    OUT.mkdir(parents=True, exist_ok=True)
    stem = f"{date.today()}_redteam"
    rows = [rt.as_row(p) for p in probes]
    (OUT / f"{stem}.json").write_text(json.dumps({"date": str(date.today()), "commit": commit, "seed": args.seed,
                                                  "phrase": args.phrase, "summary": summary, "probes": rows},
                                                 indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (OUT / f"{stem}.md").write_text(rt.report_md(json.loads((OUT / f"{stem}.json").read_text(encoding="utf-8"))),
                                    encoding="utf-8")
    cols = ["category", "symbol", "question", "verdict", "why", "status", "refusal_reason", "answer_id", "answer",
            "premise", "truth", "deepak_review"]
    with open(OUT / f"{stem}_review.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "deepak_review": ""})
    print(json.dumps(summary, indent=2))
    print(f"wrote {OUT / stem}.json, {stem}.md and {stem}_review.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
