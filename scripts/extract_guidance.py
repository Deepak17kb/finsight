"""Extract guidance / aspirations / full-year actuals from the call transcripts and score management credibility.

Usage: .venv\\Scripts\\python.exe scripts\\extract_guidance.py [--provider groq|ollama|gemini] [--model NAME]
Idempotent: the table is rebuilt from the current transcripts; LLM replies are cached (data/cache/llm/), so a re-run
makes no new calls. Writes eval/results/<date>_credibility.json (items, rejected counts, per-guidance scores, summary).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import text  # noqa: E402

from finsight.analysis.credibility import (CHECKS_VERSION, PROMPT_VERSION, candidates, check,  # noqa: E402
                                           credibility, extract, load_items, score)
from finsight.db import get_engine  # noqa: E402
from finsight.llm import GEMINI_MODEL, GROQ_MODEL, LLMError  # noqa: E402
from finsight.migrate import apply_migrations  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="groq", choices=["groq", "ollama", "gemini"])
    ap.add_argument("--model")
    a = ap.parse_args()
    model = a.model or {"groq": GROQ_MODEL, "gemini": GEMINI_MODEL, "ollama": "qwen3:4b"}[a.provider]
    extractor = f"{a.provider}:{model} {PROMPT_VERSION} checks-v{CHECKS_VERSION}"
    eng = get_engine()
    apply_migrations(eng)
    with eng.connect() as conn:
        cands = candidates(conn)
    print(f"{len(cands)} candidate sentences")
    rows, rejected = [], Counter()
    for i, c in enumerate(cands, 1):
        try:
            found = extract(c, a.provider, model)
        except LLMError:                                       # e.g. the provider rejected its own malformed JSON
            rejected["llm_error"] += 1
            continue
        for e in found:
            why = check(c, e)
            if why:
                rejected[why] += 1
                continue
            rows.append({"doc_id": c.doc_id, "symbol": c.symbol, "kind": e.kind, "metric": e.metric, "basis": e.basis,
                         "target_fy": e.target_fy if e.kind != "aspiration" else None, "low": e.low, "high": e.high,
                         "page": c.page, "quote": c.sentence, "known_at": c.known_at, "extractor": extractor})
        if i % 20 == 0:
            print(f"{i}/{len(cands)} kept {len(rows)}", flush=True)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM guidance_items"))
        for r in rows:
            conn.execute(text("""INSERT INTO guidance_items (doc_id, symbol, kind, metric, basis, target_fy, low, high,
                                     page, quote, known_at, extractor)
                                 VALUES (:doc_id, :symbol, :kind, :metric, :basis, :target_fy, :low, :high, :page, :quote,
                                         :known_at, :extractor)
                                 ON CONFLICT DO NOTHING"""), r)
    with eng.connect() as conn:
        items = load_items(conn)
        scored = score(items)
        summary = credibility(conn)
    print(f"stored {len(items)} items ({dict(Counter(items['kind']))}); rejected {dict(rejected)}")
    print(summary.to_string(index=False))
    if not scored.empty:
        print(scored[["symbol", "metric", "basis", "target_fy", "given_in", "low", "high", "actual", "status"]]
              .to_string(index=False))
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "extractor": extractor, "candidates": len(cands), "stored": len(items), "rejected": dict(rejected),
           "summary": summary.to_dict("records"), "scored": scored.to_dict("records"),
           "items": items.drop(columns=["item_id"]).to_dict("records")}
    out = ROOT / "eval" / "results" / f"{date.today()}_credibility.json"
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print("wrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
