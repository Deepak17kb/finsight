"""Report change detector on SYNTHETIC text and vectors."""

from __future__ import annotations

import numpy as np
import pandas as pd

from finsight.analysis.report_diff import _unmatched, kind_of, similarity


def test_similarity_ignores_numbers_and_detects_new_words():
    a = "Revenue grew 5% to 1,000 crore. Attrition risk remains elevated."
    assert similarity(a, a.replace("5%", "9%").replace("1,000", "2,345")) == {"cosine_tf": 1.0, "jaccard": 1.0}
    b = a + " A new litigation matter was filed against the company."
    s = similarity(a, b)
    assert s["cosine_tf"] < 1.0 and s["jaccard"] < 0.7


def test_section_kinds_from_headings():
    assert kind_of("Risk management report") == "risk"
    assert kind_of("Management's Discussion and Analysis") == "mdna"
    assert kind_of("Contingent liabilities") == "legal"
    assert kind_of(None) is None and kind_of(float("nan")) is None and kind_of("Glossary") is None


def test_unmatched_passages_are_the_ones_without_a_close_counterpart():
    e = np.eye(4, dtype=np.float32)
    old = pd.DataFrame({"page": [1, 2, 3], "v": [e[0], e[1], e[2]]})
    near = (e[0] + 0.05 * e[1]) / np.linalg.norm(e[0] + 0.05 * e[1])
    new = pd.DataFrame({"page": [10, 11], "v": [near, e[3]]})        # page 10 ~ old page 1; page 11 is new
    out = _unmatched(new, old, 0.85)
    assert list(out["page"]) == [11] and out["best_sim"].iloc[0] < 0.01
