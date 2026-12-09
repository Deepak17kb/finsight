"""Price normalisation and idempotent loading. Prices here are synthetic."""

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from finsight.ingest.prices import NoPriceData, frame_sha256, load_prices, normalize_yf, read_cache


def fake_yf(multiindex: bool = True, ticker: str = "TCS.NS") -> pd.DataFrame:
    idx = pd.to_datetime(["2025-04-01", "2025-04-02", "2025-04-03"])
    data = {
        "Adj Close": [10.0, 11.0, np.nan],
        "Close": [10.5, 11.5, np.nan],   # last row: no trade -> dropped
        "High": [11.0, 12.0, np.nan],
        "Low": [10.0, 11.0, np.nan],
        "Open": [10.2, 11.2, np.nan],
        "Volume": [1000, 2000, 0],
    }
    df = pd.DataFrame(data, index=idx)
    if multiindex:
        df.columns = pd.MultiIndex.from_product([df.columns, [ticker]], names=["Price", "Ticker"])
    return df


@pytest.mark.parametrize("multiindex", [True, False])
def test_normalize(multiindex):
    out = normalize_yf(fake_yf(multiindex), "TCS")
    assert list(out.columns) == ["symbol", "date", "open", "high", "low", "close", "adj_close", "volume"]
    assert len(out) == 2 and (out["symbol"] == "TCS").all()
    assert out["close"].tolist() == [10.5, 11.5]


def test_normalize_index_without_volume():
    raw = fake_yf(False).drop(columns=["Volume"])
    out = normalize_yf(raw, "NIFTY_IT")
    assert out["volume"].isna().all()


def test_normalize_empty_raises():
    with pytest.raises(NoPriceData):
        normalize_yf(pd.DataFrame(), "X")


def test_fetch_retries_an_empty_answer(tmp_path, monkeypatch):
    """yfinance's 'possibly delisted' empty frame can be a passing glitch: retry before giving up."""
    import yfinance

    from finsight.ingest import prices

    answers = [pd.DataFrame(), fake_yf()]
    monkeypatch.setattr(yfinance, "download", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(prices.time, "sleep", lambda s: None)
    assert len(prices.fetch_prices("TCS", "TCS.NS", cache_dir=tmp_path)) == 2
    monkeypatch.setattr(yfinance, "download", lambda *a, **k: pd.DataFrame())
    with pytest.raises(NoPriceData):
        prices.fetch_prices("DEAD", "DEAD.NS", cache_dir=tmp_path)


def test_cache_roundtrip_keeps_hash(tmp_path):
    df = normalize_yf(fake_yf(), "TCS")
    path = tmp_path / "x.csv"
    df.to_csv(path, index=False, lineterminator="\n")
    assert frame_sha256(read_cache(path)) == frame_sha256(df)


@pytest.mark.db
def test_load_is_idempotent(conn):
    df = normalize_yf(fake_yf(), "TCS")
    assert load_prices(conn, df, "TCS") == ("ok", 2)
    assert load_prices(conn, df, "TCS") == ("skipped_unchanged", 0)

    changed = df.copy()
    changed.loc[1, "close"] = 12.0                     # one corrected row
    status, written = load_prices(conn, changed, "TCS")
    assert status == "ok" and written == 1             # only the changed row is touched
    closes = conn.execute(text("SELECT close FROM prices WHERE symbol='TCS' ORDER BY date")).scalars().all()
    assert [float(c) for c in closes] == [10.5, 12.0]


@pytest.mark.db
def test_reload_after_rows_deleted(conn):
    """Same hash as last run, but rows are gone (company dropped then re-added) -> reload."""
    df = normalize_yf(fake_yf(), "TCS")
    load_prices(conn, df, "TCS")
    conn.execute(text("DELETE FROM prices WHERE symbol = 'TCS'"))
    assert load_prices(conn, df, "TCS") == ("ok", 2)


@pytest.mark.db
def test_dropping_company_deletes_its_prices(conn):
    from finsight.config import load_universe
    from finsight.ingest.companies import load_companies

    df = normalize_yf(fake_yf(), "INFY")
    load_prices(conn, df, "INFY")
    load_prices(conn, normalize_yf(fake_yf(), "NIFTY_IT"), "NIFTY_IT")
    u = load_universe()
    res = load_companies(conn, u.model_copy(update={"companies": [c for c in u.companies if c.symbol != "INFY"]}))
    assert res.removed == ["INFY"]
    counts = dict(conn.execute(text("SELECT symbol, count(*) FROM prices GROUP BY symbol")).all())
    assert "INFY" not in counts and counts["NIFTY_IT"] == 2   # index untouched
