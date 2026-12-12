"""Ask FinSight a question from the command line (Phase 5 multi-agent system), or replay a stored answer.

Usage:
    .venv\\Scripts\\python.exe scripts\\ask.py "How did Infosys's margins change over two years, and what did management say?"
    .venv\\Scripts\\python.exe scripts\\ask.py --as-of 2025-06-30 "..."
    .venv\\Scripts\\python.exe scripts\\ask.py --replay 12
    .venv\\Scripts\\python.exe scripts\\ask.py --trace "..."      # also print the plan, tool calls and LLM calls
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from finsight.agents.graph import ask  # noqa: E402
from finsight import tracing  # noqa: E402
from finsight.audit.trail import load, replay  # noqa: E402
from finsight.db import get_engine  # noqa: E402


def show(final, trace: dict | None = None) -> None:
    print(f"\n[{final.status}{' / ' + final.refusal_reason if final.refusal_reason else ''}]  answer_id={final.answer_id}"
          f"  {final.seconds}s  drafts={final.attempts}")
    print(final.text)
    if final.sources:
        print("\nSources:")
        for e in final.sources:
            print(f"  [{e.id}] {e.label} -- {e.citation[:160]}")
    if final.problems:
        print("\nVerifier rejections on the way:")
        for p in final.problems:
            print(f"  - {p}")
    if trace:
        p = trace["plan"]
        print(f"\nPlan: symbols={p['symbols']} covered={p['covered']} not_covered={p['not_covered']} "
              f"segment={p['segment']} intents={p['intents']} router={p['router']}")
        for t in p["tasks"]:
            print(f"  task {t['agent']}:{t['tool']} {t['symbols']}")
        for c in trace["tool_calls"]:
            print(f"  tool {c['agent']}:{c['tool']} ok={c['ok']} {c['seconds']}s evidence={c['evidence_ids']} "
                  f"{c.get('error') or ''} {({k: v for k, v in c['detail'].items() if k in ('provider', 'model', 'connection', 'rows', 'confidence', 'top_score', 'errors')})}")
        for c in trace["llm_calls"]:
            print(f"  llm {c['step']}: {c['provider']}/{c['model']} {c['seconds']}s cached={c['cached']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--as-of", type=date.fromisoformat)
    ap.add_argument("--replay", type=int)
    ap.add_argument("--trace", action="store_true")
    a = ap.parse_args()
    with get_engine().connect() as conn:
        if a.replay:
            rep = replay(conn, a.replay)
            conn.commit()
            print(f"replay of {a.replay} -> {rep.replay_id}: {'IDENTICAL' if rep.identical else 'DIFFERENT'}")
            for d in rep.differences:
                print(f"  - {d}")
            show(rep.final)
            return
        if not a.question:
            ap.error("give a question or --replay ID")
        final = ask(conn, a.question, as_of=a.as_of)
        conn.commit()
        show(final, load(conn, final.answer_id) if a.trace else None)
    tracing.flush()


if __name__ == "__main__":
    main()
