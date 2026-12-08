"""Related-party disclosure checks (finsight/analysis/related_party.py) on synthetic annual-report text."""

from __future__ import annotations

from finsight.analysis.related_party import check_text


def test_nil_aoc2_answers_and_the_arms_length_statement_are_found():
    chunks = [(37, "1. Details of contracts or arrangements or transactions not at arm’s length basis: Not Applicable "
                   "(a) Name(s) of the related party"),
              (25, "All the transactions with related parties entered into by the Company during FY 2025-26 were on "
                   "an arm’s length basis and in the ordinary course of business."),
              (81, "The policy on material related party transactions is on the website.")]
    bad, nil, stmt, material = check_text(chunks)
    assert bad == [] and [q.page for q in nil] == [37]
    assert stmt is not None and stmt.page == 25 and "arm’s length" in stmt.text
    assert material == [81]


def test_a_non_nil_aoc2_answer_is_reported_with_its_page():
    chunks = [(140, "Details of contracts or arrangements or transactions not at arm's length basis: "
                    "(a) Name of the related party: Promoter Holdings Pvt Ltd (b) Nature: lease of office premises "
                    "(c) Duration: 5 years (d) Salient terms: rent of Rs 12 crore per year")]
    bad, nil, _, _ = check_text(chunks)
    assert [q.page for q in bad] == [140] and nil == []
    assert "not at arm's length" in bad[0].text and "Promoter Holdings" in bad[0].text   # quote shows the answer
