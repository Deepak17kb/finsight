"""Q&A evasiveness over all 30 earnings-call transcripts (Phase 4).

Usage: .venv\\Scripts\\python.exe scripts\\run_evasiveness.py
Writes eval/results/<date>_evasiveness_v<rules>.json (summary + every flagged pair with pages) and prints a seeded
random sample of flagged pairs for the hand check recorded in eval/results/<date>_evasiveness_review.md.
"""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

from finsight.analysis.evasiveness import LOW_RELEVANCE_QUANTILE, RULES_VERSION, analyse
from finsight.db import get_engine

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    with get_engine().connect() as conn:
        df = analyse(conn)
    cut = float(df["relevance"].quantile(LOW_RELEVANCE_QUANTILE))
    by_co = (df.groupby("symbol").agg(pairs=("relevance", "size"), mean_relevance=("relevance", "mean"),
                                      declined=("declined", "sum"), possibly_evasive=("possibly_evasive", "sum"))
             .assign(evasive_share=lambda x: (x["possibly_evasive"] / x["pairs"]).round(3)).round(3))
    cols = ["symbol", "fiscal_year", "fiscal_quarter", "path", "analyst", "q_page", "answerers", "a_page",
            "relevance", "answer_words", "deflect_phrase", "direct_reply", "not_an_answer", "question", "answer"]
    flagged = df[df["possibly_evasive"] | df["declined"]].copy()
    flagged["question"] = flagged["question"].str.slice(0, 600)
    flagged["answer"] = flagged["answer"].str.slice(0, 800)
    res = {"date": str(date.today()), "rules_version": RULES_VERSION,
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "pairs": int(len(df)), "transcripts": int(df["path"].nunique()),
           "low_relevance_cutoff": round(cut, 4),
           "declined": int(df["declined"].sum()), "possibly_evasive": int(df["possibly_evasive"].sum()),
           "by_company": by_co.reset_index().to_dict("records"),
           "flagged": flagged[cols + ["declined", "possibly_evasive"]].to_dict("records")}
    out = ROOT / "eval" / "results" / f"{date.today()}_evasiveness_v{RULES_VERSION}.json"
    out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print(by_co.to_string())
    print(f"pairs {len(df)}, low-relevance cutoff {cut:.4f}, declined {res['declined']}, "
          f"possibly evasive {res['possibly_evasive']}")
    sample = df[df["possibly_evasive"]].sample(min(15, int(df["possibly_evasive"].sum())), random_state=0)
    for r in sample.itertuples():
        print(f"\n--- {r.symbol} FY{r.fiscal_year} Q{r.fiscal_quarter} p{r.q_page}-{r.a_page} rel {r.relevance:.4f} "
              f"words {r.answer_words} phrase {r.deflect_phrase!r}\nQ ({r.analyst}): {r.question[:400]}\n"
              f"A ({', '.join(r.answerers)}): {r.answer[:500]}")
    print("\nwrote", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
