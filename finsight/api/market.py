"""Market pulse for the web UI: latest prices, moves over 1D/1W/1M/1Y, sparklines, and the latest results filings.

Every value comes from the database as known on `as_of`: prices from `prices_clean` (dated on or before `as_of`),
results from `headline_facts(as_of)`. Returns use adjusted closes (splits and bonuses), the shown price is the close.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection

INDEX = "NIFTY_IT"
WINDOWS = {"1D": None, "1W": 7, "1M": 30, "1Y": 365}   # None = previous trading day
SPARK_POINTS = 60                                       # trading days in each sparkline


def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return round((a / b - 1) * 100, 2)


def pulse(conn: Connection, as_of: date) -> dict:
    names = {r.symbol: (r.name, r.segment) for r in conn.execute(text("SELECT symbol, name, segment FROM public.companies"))}
    rows = conn.execute(text("""
        SELECT symbol, date, close::float AS close, COALESCE(adj_close, close)::float AS adj
        FROM prices_clean
        WHERE date <= :d AND date > :start AND (symbol = ANY(:syms))
        ORDER BY symbol, date
    """), {"d": as_of, "start": as_of - timedelta(days=400), "syms": [*names, INDEX]}).all()
    series: dict[str, list] = {}
    for r in rows:
        series.setdefault(r.symbol, []).append(r)

    def summarise(sym: str) -> dict | None:
        s = series.get(sym)
        if not s:
            return None
        last = s[-1]
        chg = {}
        for k, days in WINDOWS.items():
            if days is None:
                base = s[-2].adj if len(s) > 1 else None
            else:
                cut = last.date - timedelta(days=days)
                older = [p for p in s if p.date <= cut]
                base = older[-1].adj if older else None
            chg[k] = _pct(last.adj, base)
        return {"date": last.date.isoformat(), "last": round(last.close, 2), "chg": chg,
                "spark": [round(p.adj, 2) for p in s[-SPARK_POINTS:]]}

    out = []
    for sym, (name, seg) in names.items():
        m = summarise(sym)
        if m:
            out.append({"symbol": sym, "name": name, "segment": seg, **m})
    idx = summarise(INDEX)
    if idx:                                              # one year of dated adjusted closes, for the overview chart
        cut = series[INDEX][-1].date - timedelta(days=365)
        idx["history"] = [[p.date.isoformat(), round(p.adj, 2)] for p in series[INDEX] if p.date >= cut]
    through = max((c["date"] for c in out), default=None)
    return {"as_of": as_of.isoformat(), "through": through,
            "index": {"symbol": INDEX, "name": "NIFTY IT", **idx} if idx else None,
            "companies": out}


def recent_results(conn: Connection, as_of: date, limit: int = 12) -> list[dict]:
    """Latest quarterly results per company, newest filing first, with revenue and its YoY change."""
    rows = conn.execute(text("""
        SELECT symbol, fiscal_year, fiscal_quarter, value::float AS value, known_at
        FROM headline_facts(:d, 'headline', NULL, ARRAY['revenue'])
        WHERE period_type = 'quarter'
    """), {"d": as_of}).all()
    by: dict[str, dict[tuple[int, int], tuple[float, date]]] = {}
    for r in rows:
        by.setdefault(r.symbol, {})[(r.fiscal_year, r.fiscal_quarter)] = (r.value, r.known_at)
    names = dict(conn.execute(text("SELECT symbol, name FROM public.companies")).all())
    feed = []
    for sym, q in by.items():
        (fy, fq), (val, known) = max(q.items(), key=lambda kv: kv[0])
        prior = q.get((fy - 1, fq))
        feed.append({"symbol": sym, "name": names.get(sym, sym), "period": f"Q{fq} FY{fy}", "filed": known.isoformat(),
                     "revenue_cr": round(val / 1e7, 1),
                     "revenue_yoy": _pct(val, prior[0]) if prior else None})
    feed.sort(key=lambda f: (f["filed"], f["symbol"]), reverse=True)
    return feed[:limit]
