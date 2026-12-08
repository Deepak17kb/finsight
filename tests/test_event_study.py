"""Event study on SYNTHETIC returns: known beta and a known abnormal return must be recovered, with no look-ahead."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from finsight.analysis.event_study import study


def synthetic(shock_day0: float = 0.05, later_shock: float = 0.0, seed: int = 0):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", periods=400)
    m = rng.normal(0.0005, 0.01, len(days))
    s = 0.0002 + 1.2 * m + rng.normal(0, 0.005, len(days))
    ev = 300
    s[ev] += shock_day0
    s[ev + 5] += later_shock
    return pd.DataFrame({"X": s, "NIFTY_IT": m}, index=days), days[ev].date()


def test_recovers_beta_and_abnormal_return():
    rets, d0 = synthetic()
    r = study(rets, "X", d0)
    assert r is not None and r.day0 == d0
    assert abs(r.beta - 1.2) < 0.1 and r.n_est == 230
    assert abs(r.car["car_m1_p1"] - 0.05) < 0.02 and r.t["car_m1_p1"] > 4
    assert abs(r.car["car_m10_m2"]) < 0.03


def test_event_on_a_holiday_uses_the_next_trading_day():
    rets, d0 = synthetic()
    sat = pd.Timestamp(d0) - pd.Timedelta(days=pd.Timestamp(d0).weekday() + 2)       # the Saturday before
    r = study(rets, "X", sat.date())
    assert r.day0 == (pd.Timestamp(sat) + pd.offsets.BDay(1)).date()


def test_no_look_ahead_in_the_market_model():
    a, d0 = synthetic(later_shock=0.0)
    b, _ = synthetic(later_shock=0.5)                 # a huge move after the event must not change the fit
    ra, rb = study(a, "X", d0), study(b, "X", d0)
    assert (ra.alpha, ra.beta, ra.sigma) == (rb.alpha, rb.beta, rb.sigma)
    assert ra.car["car_m1_p1"] == rb.car["car_m1_p1"] and rb.car["car_p2_p10"] > ra.car["car_p2_p10"] + 0.4


def test_too_little_history_returns_none():
    rets, _ = synthetic()
    assert study(rets, "X", rets.index[60].date()) is None
    assert study(rets, "X", date(2030, 1, 1)) is None
