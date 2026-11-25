from datetime import date

import pytest
import yaml

from finsight.config import Universe, load_universe
from finsight.fiscal import fiscal_quarter_of, fiscal_year_of, label, period_bounds, previous_quarter


def test_universe_shape():
    u = load_universe()
    assert len(u.companies) == 26
    for seg in ("IT Services", "AI & Engineering", "Fintech"):
        assert sum(c.segment == seg for c in u.companies) >= 5
    assert {c.segment for c in u.companies} == {"IT Services", "AI & Engineering", "Fintech"}
    covered = {c.symbol for c in u.companies if c.doc_coverage}
    assert covered == {"TCS", "INFY", "HCLTECH", "PERSISTENT", "PAYTM"}
    assert all(c.yf_ticker.endswith(".NS") for c in u.companies)
    assert u.market_index.symbol == "NIFTY_IT"


def test_universe_rejects_duplicates():
    raw = yaml.safe_load(open("config/companies.yaml", encoding="utf-8"))
    raw["companies"].append(dict(raw["companies"][0]))
    with pytest.raises(ValueError, match="duplicate"):
        Universe.model_validate(raw)


@pytest.mark.parametrize(
    "d, fy, fq",
    [
        (date(2025, 4, 1), 2026, 1),
        (date(2025, 6, 30), 2026, 1),
        (date(2025, 7, 1), 2026, 2),
        (date(2025, 12, 31), 2026, 3),
        (date(2026, 1, 1), 2026, 4),
        (date(2026, 3, 31), 2026, 4),
    ],
)
def test_fiscal_of_date(d, fy, fq):
    assert fiscal_year_of(d) == fy
    assert fiscal_quarter_of(d) == fq


def test_period_bounds():
    assert period_bounds(2026) == (date(2025, 4, 1), date(2026, 3, 31))
    assert period_bounds(2026, 1) == (date(2025, 4, 1), date(2025, 6, 30))
    assert period_bounds(2026, 3) == (date(2025, 10, 1), date(2025, 12, 31))
    assert period_bounds(2026, 4) == (date(2026, 1, 1), date(2026, 3, 31))
    assert period_bounds(2024, 4) == (date(2024, 1, 1), date(2024, 3, 31))
    with pytest.raises(ValueError):
        period_bounds(2026, 5)


def test_quarters_tile_the_year():
    for fy in (2020, 2024, 2026):
        bounds = [period_bounds(fy, q) for q in (1, 2, 3, 4)]
        assert bounds[0][0] == period_bounds(fy)[0]
        assert bounds[-1][1] == period_bounds(fy)[1]
        for (_, end), (start, _) in zip(bounds, bounds[1:]):
            assert (start - end).days == 1


def test_previous_quarter_and_label():
    assert previous_quarter(2026, 1) == (2025, 4)
    assert previous_quarter(2026, 3) == (2026, 2)
    assert label(2026, 2) == "FY2026 Q2"
    assert label(2026) == "FY2026"
