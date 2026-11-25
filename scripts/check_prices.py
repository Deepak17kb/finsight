"""Price-data quality checks -> report + data_quality_flags (flag_type='price_anomaly').

Per symbol:
  invalid  close <= 0, high < low, close outside [low, high] (0.5% slack), volume < 0
  gap      > 7 calendar days between consecutive trading days (NSE holidays + weekends never exceed this)
  stale    last price older than 7 days
  spike    |daily move in adj_close| > 20% that reverses by > 15% the next day (a likely bad print);
           large one-way moves without a reversal are reported but not flagged (they can be real)
Usage:  .venv\\Scripts\\python.exe scripts\\check_prices.py
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from finsight.db import get_engine

FLAG = "price_anomaly"

# Investigated by hand (2026-11-26).
KNOWN_GENUINE = {
    ("COFORGE", "2020-03-23"): "COVID crash: NIFTY IT fell 9.6% the same day; Coforge (high beta, thin volume) fell harder "
                               "and rebounded with the market. Genuine; kept.",
}


def main() -> None:
    engine = get_engine()
    with engine.connect() as c:
        df = pd.read_sql(text("SELECT symbol, date, open, high, low, close, adj_close, volume FROM prices ORDER BY symbol, date"), c)
    for col in ("open", "high", "low", "close", "adj_close"):
        df[col] = df[col].astype(float)
    df["date"] = pd.to_datetime(df["date"])
    flags: list[dict] = []
    big_moves: list[str] = []
    print(f"{'symbol':<12}{'rows':>6}  {'first':<11}{'last':<11}{'invalid':>8}{'gaps':>6}{'spikes':>7}{'big moves':>10}")
    for sym, g in df.groupby("symbol"):
        g = g.reset_index(drop=True)
        inv = g[(g.close <= 0) | (g.high < g.low) | (g.close > g.high * 1.005) | (g.close < g.low * 0.995) | (g.volume < 0)]
        for r in inv.itertuples():
            flags.append({"symbol": sym, "kind": "invalid", "date": str(r.date.date()),
                          "detail": f"o={r.open} h={r.high} l={r.low} c={r.close} v={r.volume}"})
        gaps = g.date.diff().dt.days
        gap_rows = g[gaps > 7]
        for i in gap_rows.index:
            flags.append({"symbol": sym, "kind": "gap", "date": str(g.date[i].date()),
                          "detail": f"{int(gaps[i])} days since {g.date[i - 1].date()}"})
        ret = g.adj_close.pct_change()
        nxt = ret.shift(-1)
        # Listing day not adjusted for a later split/bonus (Yahoo quirk; seen on CDSL): the first
        # row is ~2x/5x/10x the rest, so day-2 "moves" by about -50%/-80%/-90% with no news.
        if len(g) > 2 and ret[1] < -0.40:
            flags.append({"symbol": sym, "kind": "listing_day_unadjusted", "date": str(g.date[0].date()), "exclude": True,
                          "detail": f"listing-day close {g.close[0]} vs next day {g.close[1]} ({ret[1]:+.1%}); "
                                    "not adjusted for a later split/bonus. Excluded from prices_clean."})
            ret[1] = float("nan")
        spikes = g[(ret.abs() > 0.20) & (nxt.abs() > 0.15) & (ret * nxt < 0)]
        for i in spikes.index:
            flags.append({"symbol": sym, "kind": "spike", "date": str(g.date[i].date()),
                          "detail": f"move {ret[i]:+.1%} then {nxt[i]:+.1%}"})
        moves = g[(ret.abs() > 0.15) & ~g.index.isin(spikes.index)]
        big_moves += [f"{sym} {g.date[i].date()} {ret[i]:+.1%}" for i in moves.index]
        if g.date.iloc[-1].date() < date.today() - timedelta(days=7):
            flags.append({"symbol": sym, "kind": "stale", "date": str(g.date.iloc[-1].date()), "detail": "no recent prices"})
        print(f"{sym:<12}{len(g):>6}  {str(g.date.iloc[0].date()):<11}{str(g.date.iloc[-1].date()):<11}"
              f"{len(inv):>8}{len(gap_rows):>6}{len(spikes):>7}{len(moves):>10}")
    with engine.begin() as c:
        c.execute(text("DELETE FROM data_quality_flags WHERE flag_type = :t"), {"t": FLAG})
        for f in flags:
            note = KNOWN_GENUINE.get((f["symbol"], f["date"]))
            c.execute(text("INSERT INTO data_quality_flags (symbol, flag_type, details, resolved) "
                           "VALUES (:s, :t, CAST(:d AS jsonb), :r)"),
                      {"s": f["symbol"] if f["symbol"] != "NIFTY_IT" else None, "t": FLAG, "r": bool(note or f.get("exclude")),
                       "d": json.dumps({"kind": f["kind"], "date": f["date"], "detail": note or f["detail"],
                                        "series": f["symbol"], "exclude": bool(f.get("exclude"))})})
    counts = ", ".join(f"{k}={sum(x['kind'] == k for x in flags)}"
                       for k in ("invalid", "gap", "spike", "stale", "listing_day_unadjusted"))
    print(f"\nflags written: {len(flags)}  ({counts})")
    for f in flags[:25]:
        print(f"   {f['kind']:<8}{f['symbol']:<12}{f['date']}  {f['detail']}")
    print(f"\nlarge one-way daily moves (>15%, not reversed; reported only): {len(big_moves)}")
    for m in big_moves[:30]:
        print("   ", m)


if __name__ == "__main__":
    main()
