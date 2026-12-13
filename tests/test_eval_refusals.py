"""CI eval subset: the refusals that code decides, on every eval set's unanswerable questions.

The brief asks CI to run "a small eval subset on every push". The full eval needs LLM keys and the private
documents, so CI cannot run it. The planner's refusal decisions are code: speculative questions, future periods
and commentary about companies without documents. They need no LLM, no keys and no data beyond the company list.
This test runs each unanswerable eval question through the planner and checks the refusal reason.

This is a regression guard, not tuning: the questions and their expected reasons are Deepak's, and nothing is
changed to make them pass. Rows whose reason only the Writer (an LLM) can decide, such as ``not_in_data``, are
listed and skipped, never faked.

The latest reported fiscal year is fixed at 2027, the real data's latest year on 2026-12-13 (Q2 FY2027), because
the test database holds no facts.
"""

from __future__ import annotations

import csv

import pytest

from finsight.agents import planner as pl
from finsight.config import ROOT
from finsight.evalsets import EVAL_FILES

# The rows the planner refuses by itself, as of 2026-12-13. The other unanswerable rows are refused by the Writer
# (an LLM), and were refused for the right reason in the full eval runs:
# - Q029 (headcount in FY2028) counts as a document question, and future years are let through for those because
#   guidance about a future year is answerable;
# - Q030 (highest shareholder returns) is not matched by the speculative-question rule;
# - Q028 is not_in_data.
# Do not widen the planner's rules to make them code-decided because of this list: that would be tuning on the eval.
PLANNER_DECIDED = {"Q026", "Q027", "N020", "N021", "N022"}


def _refusal_rows() -> list[tuple[str, str, str]]:
    rows = []
    for path in EVAL_FILES:
        with open(ROOT / path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["answerable"].strip().lower() == "no":
                    rows.append((r["id"], r["question"], r["refusal_reason"].strip()))
    return rows


ROWS = _refusal_rows()


def test_there_are_refusal_questions_to_check():
    assert PLANNER_DECIDED <= {qid for qid, _, _ in ROWS}


@pytest.mark.parametrize("qid, question, reason", ROWS, ids=[r[0] for r in ROWS])
def test_planner_refuses_for_the_expected_reason(conn, monkeypatch, qid, question, reason):
    if qid not in PLANNER_DECIDED:
        pytest.skip(f"{qid} ({reason}) is refused by the Writer, an LLM, not by the planner")
    monkeypatch.setattr(pl, "latest_reported_year", lambda c, s, d: 2027)
    p, rep = pl.plan(conn, question, use_llm=False)
    assert rep is None
    got = p.refusal.reason if p.refusal else (p.abstentions[0].reason if p.abstentions else None)
    assert got == reason, f"{qid}: planner gave {got!r}, eval expects {reason!r}"
