"""Q&A evasiveness rules (finsight/analysis/evasiveness.py); the cross-encoder itself is not loaded here."""

from __future__ import annotations

import math

import pytest

from finsight.analysis.evasiveness import (CONFIRM, DECLINE, DEFLECT, NOT_AN_ANSWER, Turn, is_possibly_evasive,
                                           qa_pairs)


def _t(speaker, role, page, text):
    return Turn(speaker, role, page, text)


def test_questions_pair_with_the_management_turns_that_follow():
    ts = [_t("Moderator", "moderator", 1, "The first question is from Asha."),
          _t("Asha", "analyst", 2, "Could you talk about the margin outlook for the next year please?"),
          _t("CFO", "management", 2, "Margins should stay in the band."),
          _t("CEO", "management", 3, "And demand is stable."),
          _t("Asha", "analyst", 3, "Thanks, that is all from my side for now."),     # no question
          _t("Ravi", "analyst", 4, "What is the headcount plan for the second half?"),
          _t("Moderator", "moderator", 4, "Next question.")]                     # nobody answered Ravi
    ps = qa_pairs(ts)
    assert len(ps) == 1
    p = ps[0]
    assert p["analyst"] == "Asha" and p["q_page"] == 2 and p["a_page"] == 2
    assert p["answerers"] == ["CEO", "CFO"]
    assert p["answer"] == "Margins should stay in the band. And demand is stable."


@pytest.mark.parametrize("answer", ["we don't give forward-looking guidance", "We do not disclose margins of the "
                                    "acquisitions.", "No comments towards any guidance", "we are not going to share"])
def test_explicit_declines(answer):
    assert DECLINE.search(answer)


@pytest.mark.parametrize("answer, direct", [("Yes, that's correct.", True), ("No.", True), ("That's right.", True),
                                            ("I think, no impact. We did a press release.", True),
                                            ("Sure.", True), ("It's two days away. So let's just wait now.", False),
                                            ("Nobody knows.", False)])
def test_direct_replies(answer, direct):
    assert bool(CONFIRM.search(answer)) is direct


def test_deflection_and_not_an_answer_phrases():
    assert DEFLECT.search("It's two days away. So let's just wait now.")
    assert NOT_AN_ANSWER.search("Can you just go to the first question again?")
    assert NOT_AN_ANSWER.search("I wouldn't… Sorry, please finish.")
    assert not NOT_AN_ANSWER.search("Revenue grew 4% this quarter.")


def test_flag_rule():
    cut = 0.01
    assert is_possibly_evasive(0.0, cut, 10, None, direct=False, not_answer=False)          # short, not direct
    assert not is_possibly_evasive(0.0, cut, 2, None, direct=True, not_answer=False)        # "Yes."
    assert not is_possibly_evasive(0.0, cut, 8, None, direct=False, not_answer=True)        # "please repeat"
    assert is_possibly_evasive(0.0, cut, 200, "too early to say", direct=False, not_answer=False)
    assert not is_possibly_evasive(0.5, cut, 10, "too early to say", direct=False, not_answer=False)  # relevant
    # a missing phrase arrives from pandas as NaN, which is truthy: it must not count as a deflection
    assert not is_possibly_evasive(0.0, cut, 200, math.nan, direct=False, not_answer=False)
