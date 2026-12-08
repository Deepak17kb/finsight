"""Text-to-SQL training pairs (Phase 3): question -> SQL over the approved quant views, each verified by execution.

How the pairs are made (no LLM, no hand-typed numbers):
  - ~28 question families (single figures, growth, margins, ranks, peers, trends, prices, returns,
    shareholding, auditors, governance events). Each has several hand-written phrasings and one SQL template.
  - Parameters (company, metric, year, quarter, date) are sampled from what exists in the database; a pair is kept
    only if its SQL runs as finsight_quant and returns at least one row with no NULL in the first row.
  - Company names vary (symbol, full name, short name), so the model learns the name -> symbol mapping that the
    schema prompt lists.
  - The pairs teach SQL skills and the schema (CLAUDE.md rule 6); answers are never stored, only the SQL.

Split: dev pairs use a phrasing that never appears in training (last phrasing of each family), so dev measures
paraphrase robustness, not memorised wording. Settings are chosen on dev only.

Eval overlap (rule 5): any (company, fiscal year) that an eval question in eval/questions*.csv asks about is never
used, and no question may be a near-duplicate of an eval question (tested in tests/test_sql_pairs.py).

Usage: .venv\\Scripts\\python.exe scripts\\make_sql_pairs.py [--train 1000 --dev 150 --seed 0]
Writes data/labels/sql_pairs_{train,dev}.jsonl and, for the Colab notebook, data/labels/sql_sft_{train,dev}.jsonl
(chat format: system = finsight.quant.sql.schema_prompt(), user = question, assistant = SQL).
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from finsight.db import get_engine
from finsight.quant.sql import run_sql, schema_prompt

ROOT = Path(__file__).resolve().parent.parent
OUT_TRAIN = ROOT / "data" / "labels" / "sql_pairs_train.jsonl"
OUT_DEV = ROOT / "data" / "labels" / "sql_pairs_dev.jsonl"
SFT = {"train": ROOT / "data" / "labels" / "sql_sft_train.jsonl", "dev": ROOT / "data" / "labels" / "sql_sft_dev.jsonl"}
EVAL_FILES = [ROOT / "eval" / "questions.csv", ROOT / "eval" / "questions_new.csv"]

NAMES = {
    "TCS": ["TCS", "Tata Consultancy Services"], "INFY": ["Infosys"], "HCLTECH": ["HCLTech", "HCL Technologies"],
    "WIPRO": ["Wipro"], "TECHM": ["Tech Mahindra", "TechM"], "LTM": ["LTIMindtree", "LTM"], "MPHASIS": ["Mphasis"],
    "ZENSARTECH": ["Zensar", "Zensar Technologies"], "PERSISTENT": ["Persistent", "Persistent Systems"],
    "COFORGE": ["Coforge"], "CYIENT": ["Cyient"], "HAPPSTMNDS": ["Happiest Minds"], "KPITTECH": ["KPIT", "KPIT Technologies"],
    "LATENTVIEW": ["LatentView", "LatentView Analytics"], "LTTS": ["LTTS", "L&T Technology Services"],
    "MAPMYINDIA": ["MapmyIndia", "C.E. Info Systems"], "TANLA": ["Tanla", "Tanla Platforms"], "TATAELXSI": ["Tata Elxsi"],
    "TATATECH": ["Tata Technologies"], "BSE": ["BSE"], "CAMS": ["CAMS", "Computer Age Management Services"],
    "CDSL": ["CDSL", "Central Depository Services"], "KFINTECH": ["KFin Technologies", "KFintech"],
    "OFSS": ["Oracle Financial Services Software", "OFSS"], "PAYTM": ["Paytm", "One 97 Communications"],
    "POLICYBZR": ["PB Fintech", "PolicyBazaar"],
}
METRICS = {  # metric -> natural names
    "revenue": ["revenue", "revenue from operations"], "net_profit": ["net profit", "profit after tax", "PAT"],
    "net_profit_owners": ["profit attributable to owners", "net profit attributable to shareholders"],
    "profit_before_tax": ["profit before tax", "PBT"], "employee_cost": ["employee benefit expenses", "employee costs"],
    "other_income": ["other income"], "finance_cost": ["finance costs", "interest costs"],
    "depreciation": ["depreciation and amortisation"], "total_expenses": ["total expenses"],
    "total_income": ["total income"], "tax_expense": ["tax expense"],
    "eps_basic": ["basic EPS", "basic earnings per share"], "eps_diluted": ["diluted EPS"],
}
BALANCE = {"total_assets": ["total assets"], "total_equity": ["total equity"], "total_debt": ["total debt", "borrowings"],
           "cash_and_equivalents": ["cash and cash equivalents"], "equity_owners": ["equity attributable to owners"]}
GROWTH_METRICS = ["revenue", "net_profit", "profit_before_tax", "employee_cost", "total_expenses", "other_income"]
SEGMENTS = {"IT Services": ["IT services", "IT Services"], "AI & Engineering": ["AI & Engineering", "AI and engineering"],
            "Fintech": ["fintech", "Fintech"]}
EVENT_TYPES = {"auditor_appointment": "auditor appointments", "auditor_resignation": "auditor resignations",
               "auditor_change": "auditor changes", "exchange_clarification": "exchange clarifications"}
QNAMES = {1: "April-June", 2: "July-September", 3: "October-December", 4: "January-March"}


def fy_text(fy: int, rng: random.Random) -> str:
    return rng.choice([f"FY{fy}", f"FY{fy % 100}", f"fiscal {fy}", f"the year ended March {fy}"])


def q_text(fy: int, q: int, rng: random.Random) -> str:
    cal = fy - 1 if q <= 3 else fy
    return rng.choice([f"Q{q} FY{fy}", f"Q{q} FY{fy % 100}", f"the {QNAMES[q]} {cal} quarter"])


def date_text(d: date, rng: random.Random) -> str:
    return rng.choice([d.isoformat(), f"{d.day} {d:%B} {d.year}", f"{d:%B} {d.day}, {d.year}"])


@dataclass
class Family:
    name: str
    phrasings: list[str]                      # format strings over the sampled slots
    sql: str                                  # format string over the same slots
    sample: Callable[[random.Random, "Pools"], dict | None]
    weight: float = 1.0


class Pools:
    """What exists in the database, so sampled parameters usually return rows."""

    def __init__(self, conn, banned: set[tuple[str, int]]):
        q = lambda s: run_sql(conn, s, max_rows=100000).rows                       # noqa: E731
        self.banned = banned
        self.annual = [(s, m, fy) for s, m, fy in q("SELECT symbol, metric, fiscal_year FROM financials "
                                                     "WHERE period_type='annual'") if (s, fy) not in banned]
        self.quarter = [(s, m, fy, fq) for s, m, fy, fq in q("SELECT symbol, metric, fiscal_year, fiscal_quarter "
                                                               "FROM financials WHERE period_type='quarter'")
                        if (s, fy) not in banned]
        self.segment = dict(q("SELECT symbol, segment FROM companies"))
        self.price_range = {s: (a, b) for s, a, b in q("SELECT symbol, min(date), max(date) FROM prices GROUP BY 1")}
        self.shp = [(s, d) for s, d in q("SELECT symbol, quarter_end FROM shareholding WHERE promoter_pct IS NOT NULL")
                    if (s, fy_of(d)) not in banned]
        self.audit = [(s, fy) for s, fy in q("SELECT DISTINCT symbol, fiscal_year FROM audit_reports "
                                              "WHERE auditor_firm IS NOT NULL") if (s, fy) not in banned]
        self.events = [(s, t) for s, t in q("SELECT DISTINCT symbol, event_type FROM governance_events")]
        self.years = sorted({fy for _, _, fy in self.annual})

    def free(self, symbol: str, fy: int) -> bool:
        return (symbol, fy) not in self.banned


def fy_of(d: date) -> int:
    return d.year + (d.month > 3)


def name(s: str, rng: random.Random) -> str:
    return rng.choice(NAMES[s])


def mname(m: str, rng: random.Random) -> str:
    return rng.choice({**METRICS, **BALANCE}[m])


# ------------------------------------------------------------------ samplers --
def s_annual(metrics):
    def f(rng, P):
        cands = [r for r in P.annual if r[1] in metrics]
        s, m, fy = rng.choice(cands)
        return {"s": s, "m": m, "co": name(s, rng), "metric": mname(m, rng), "fy": fy, "fyt": fy_text(fy, rng)}
    return f


def s_quarter(metrics):
    def f(rng, P):
        s, m, fy, q = rng.choice([r for r in P.quarter if r[1] in metrics])
        return {"s": s, "m": m, "co": name(s, rng), "metric": mname(m, rng), "fy": fy, "q": q, "qt": q_text(fy, q, rng)}
    return f


def s_two(rng, P):
    s, m, fy = rng.choice([r for r in P.annual if r[1] in ("revenue", "net_profit", "employee_cost", "profit_before_tax")])
    peers = [r[0] for r in P.annual if r[1] == m and r[2] == fy and r[0] != s]
    if not peers:
        return None
    b = rng.choice(peers)
    return {"a": s, "b": b, "m": m, "coa": name(s, rng), "cob": name(b, rng), "metric": mname(m, rng), "fy": fy,
            "fyt": fy_text(fy, rng)}


def s_rank(rng, P):
    seg = rng.choice(list(SEGMENTS))
    m = rng.choice(["revenue", "net_profit", "profit_before_tax", "employee_cost", "other_income"])
    fy = rng.choice([y for y in P.years if y >= 2020])
    if not all(P.free(s, fy) for s, g in P.segment.items() if g == seg):
        return None                                       # a rank over a banned company-year would leak
    return {"seg": seg, "segt": rng.choice(SEGMENTS[seg]), "m": m, "metric": mname(m, rng), "fy": fy,
            "fyt": fy_text(fy, rng), "n": rng.choice([2, 3, 5])}


def s_all_year(rng, P):
    fy = rng.choice([y for y in P.years if y >= 2020])
    if not all(P.free(s, fy) for s in P.segment):
        return None
    m = rng.choice(["revenue", "net_profit", "profit_before_tax"])
    return {"fy": fy, "fyt": fy_text(fy, rng), "m": m, "metric": mname(m, rng),
            "seg": (seg := rng.choice(list(SEGMENTS))), "segt": rng.choice(SEGMENTS[seg])}


def s_trend(rng, P):
    s, m, fy = rng.choice([r for r in P.annual if r[1] in ("revenue", "net_profit", "employee_cost", "eps_basic")])
    y0 = fy - rng.choice([2, 3, 4])
    if not all(P.free(s, y) for y in range(y0, fy + 1)):
        return None
    return {"s": s, "m": m, "co": name(s, rng), "metric": mname(m, rng), "y0": y0, "y1": fy}


def s_price_date(rng, P):
    s = rng.choice(list(NAMES))
    a, b = P.price_range[s]
    d = a + timedelta(days=rng.randrange((b - a).days))
    if not P.free(s, fy_of(d)):
        return None
    return {"s": s, "co": name(s, rng), "d": d.isoformat(), "dt": date_text(d, rng)}


def s_price_year(rng, P):
    s = rng.choice(list(NAMES) + ["NIFTY_IT"])
    a, b = P.price_range[s]
    y = rng.randrange(a.year + 1, b.year)                 # full calendar years only
    if s != "NIFTY_IT" and not (P.free(s, y) and P.free(s, y + 1)):
        return None
    co = "the NIFTY IT index" if s == "NIFTY_IT" else name(s, rng)
    return {"s": s, "co": co, "y": y}


def s_price_window(rng, P):
    s = rng.choice(list(NAMES))
    a, b = P.price_range[s]
    d1 = a + timedelta(days=rng.randrange(400, max(401, (b - a).days)))
    d0 = d1 - timedelta(days=365)
    if not (P.free(s, fy_of(d0)) and P.free(s, fy_of(d1))):
        return None
    return {"s": s, "co": name(s, rng), "d0": d0.isoformat(), "d1": d1.isoformat(), "d1t": date_text(d1, rng)}


def s_shp(rng, P):
    s, d = rng.choice(P.shp)
    return {"s": s, "co": name(s, rng), "qe": d.isoformat(), "qet": date_text(d, rng)}


def s_shp_change(rng, P):
    s, d1 = rng.choice(P.shp)
    earlier = [d for t, d in P.shp if t == s and d < d1]
    if not earlier:
        return None
    d0 = rng.choice(earlier)
    return {"s": s, "co": name(s, rng), "q0": d0.isoformat(), "q1": d1.isoformat(),
            "q0t": date_text(d0, rng), "q1t": date_text(d1, rng)}


def s_audit(rng, P):
    s, fy = rng.choice(P.audit)
    return {"s": s, "co": name(s, rng), "fy": fy, "fyt": fy_text(fy, rng)}


def s_event(rng, P):
    s, t = rng.choice([e for e in P.events if e[1] in EVENT_TYPES])
    return {"s": s, "co": name(s, rng), "t": t, "tt": EVENT_TYPES[t]}


def s_company(rng, P):
    s = rng.choice(list(NAMES))
    return {"s": s, "co": name(s, rng)}


def s_segment(rng, P):
    seg = rng.choice(list(SEGMENTS))
    return {"seg": seg, "segt": rng.choice(SEGMENTS[seg])}


def s_best_quarter(rng, P):
    s = rng.choice(list(NAMES))
    years = sorted({fy for t, m, fy, q in P.quarter if t == s and m == "revenue"})
    if not years:
        return None
    m = rng.choice(["revenue", "net_profit"])
    return {"s": s, "co": name(s, rng), "m": m, "metric": mname(m, rng)}


ANNUAL_ALL = list(METRICS)
FAMILIES: list[Family] = [
    Family("annual_value", ["What was {co}'s {metric} in {fyt}?", "Give me {co}'s {metric} for {fyt}.",
                            "How much {metric} did {co} report for {fyt}?", "{co} {metric} {fyt}?"],
           "SELECT value, unit FROM quant.financials WHERE symbol = '{s}' AND metric = '{m}' "
           "AND period_type = 'annual' AND fiscal_year = {fy}", s_annual(ANNUAL_ALL), 3),
    Family("balance_value", ["What were {co}'s {metric} at the end of {fyt}?", "Show {co}'s {metric} as of {fyt}.",
                             "How large were {co}'s {metric} in {fyt}?", "{metric} of {co}, {fyt}?"],
           "SELECT value, unit FROM quant.financials WHERE symbol = '{s}' AND metric = '{m}' "
           "AND period_type = 'annual' AND fiscal_year = {fy}", s_annual(list(BALANCE)), 1),
    Family("quarter_value", ["What was {co}'s {metric} in {qt}?", "Give {co}'s {metric} for {qt}.",
                             "How much {metric} did {co} post in {qt}?", "{co} {metric} in {qt}?"],
           "SELECT value, unit FROM quant.financials WHERE symbol = '{s}' AND metric = '{m}' "
           "AND period_type = 'quarter' AND fiscal_year = {fy} AND fiscal_quarter = {q}", s_quarter(ANNUAL_ALL), 3),
    Family("annual_growth", ["By what percentage did {co}'s {metric} grow in {fyt} versus the previous year?",
                             "What was {co}'s year-on-year {metric} growth in {fyt}?",
                             "How much did {co}'s {metric} change in {fyt} compared with a year earlier, in percent?",
                             "{co}: {metric} growth for {fyt} (%)?"],
           "SELECT round(100 * (c.value - p.value) / abs(p.value), 2) AS growth_pct FROM quant.financials c "
           "JOIN quant.financials p ON p.symbol = c.symbol AND p.metric = c.metric AND p.period_type = 'annual' "
           "AND p.fiscal_year = c.fiscal_year - 1 WHERE c.symbol = '{s}' AND c.metric = '{m}' "
           "AND c.period_type = 'annual' AND c.fiscal_year = {fy}", s_annual(GROWTH_METRICS), 2.5),
    Family("quarter_yoy", ["What was {co}'s year-on-year {metric} growth in {qt}?",
                           "By how much did {co}'s {metric} in {qt} grow over the same quarter last year, in percent?",
                           "How did {co}'s {metric} in {qt} compare with the same quarter a year before (% change)?",
                           "{co} {metric} YoY change, {qt}?"],
           "SELECT round(100 * (c.value - p.value) / abs(p.value), 2) AS yoy_pct FROM quant.financials c "
           "JOIN quant.financials p ON p.symbol = c.symbol AND p.metric = c.metric AND p.period_type = 'quarter' "
           "AND p.fiscal_year = c.fiscal_year - 1 AND p.fiscal_quarter = c.fiscal_quarter WHERE c.symbol = '{s}' "
           "AND c.metric = '{m}' AND c.period_type = 'quarter' AND c.fiscal_year = {fy} AND c.fiscal_quarter = {q}",
           s_quarter(GROWTH_METRICS), 2),
    Family("quarter_qoq", ["What was {co}'s quarter-on-quarter {metric} growth in {qt}?",
                           "By what percent did {co}'s {metric} change in {qt} versus the previous quarter?",
                           "How much did {co}'s {metric} move sequentially in {qt}, in percent?",
                           "{co} sequential {metric} growth, {qt}?"],
           "SELECT round(100 * (c.value - p.value) / abs(p.value), 2) AS qoq_pct FROM quant.financials c "
           "JOIN quant.financials p ON p.symbol = c.symbol AND p.metric = c.metric AND p.period_type = 'quarter' "
           "AND p.fiscal_year * 4 + p.fiscal_quarter = c.fiscal_year * 4 + c.fiscal_quarter - 1 "
           "WHERE c.symbol = '{s}' AND c.metric = '{m}' AND c.period_type = 'quarter' AND c.fiscal_year = {fy} "
           "AND c.fiscal_quarter = {q}", s_quarter(GROWTH_METRICS), 2),
    Family("annual_margin", ["What was {co}'s {metric} as a percentage of revenue in {fyt}?",
                             "Compute {co}'s {metric} margin for {fyt}.",
                             "What share of revenue did {co}'s {metric} represent in {fyt}?",
                             "{co} {metric} to revenue ratio, {fyt} (%)?"],
           "SELECT round(100 * n.value / r.value, 2) AS pct_of_revenue FROM quant.financials n "
           "JOIN quant.financials r ON r.symbol = n.symbol AND r.period_type = 'annual' "
           "AND r.fiscal_year = n.fiscal_year AND r.metric = 'revenue' WHERE n.symbol = '{s}' AND n.metric = '{m}' "
           "AND n.period_type = 'annual' AND n.fiscal_year = {fy}",
           s_annual(["net_profit", "profit_before_tax", "employee_cost", "other_income", "depreciation"]), 2),
    Family("quarter_margin", ["What was {co}'s {metric} as a percentage of revenue in {qt}?",
                              "Work out {co}'s {metric} margin in {qt}.",
                              "In {qt}, what percent of {co}'s revenue was {metric}?",
                              "{co} {metric}/revenue for {qt}?"],
           "SELECT round(100 * n.value / r.value, 2) AS pct_of_revenue FROM quant.financials n "
           "JOIN quant.financials r ON r.symbol = n.symbol AND r.period_type = 'quarter' "
           "AND r.fiscal_year = n.fiscal_year AND r.fiscal_quarter = n.fiscal_quarter AND r.metric = 'revenue' "
           "WHERE n.symbol = '{s}' AND n.metric = '{m}' AND n.period_type = 'quarter' AND n.fiscal_year = {fy} "
           "AND n.fiscal_quarter = {q}", s_quarter(["net_profit", "profit_before_tax", "employee_cost"]), 1.5),
    Family("compare_two", ["Compare {coa} and {cob} on {metric} in {fyt}.",
                           "Which was higher in {fyt}, {coa}'s or {cob}'s {metric}?",
                           "Show {metric} for {coa} and {cob} in {fyt}.",
                           "{coa} vs {cob}: {metric}, {fyt}?"],
           "SELECT symbol, value FROM quant.financials WHERE symbol IN ('{a}', '{b}') AND metric = '{m}' "
           "AND period_type = 'annual' AND fiscal_year = {fy} ORDER BY value DESC", s_two, 2),
    Family("rank_segment", ["Which {n} {segt} companies had the highest {metric} in {fyt}?",
                            "Top {n} {segt} companies by {metric} in {fyt}?",
                            "List the {n} largest {segt} companies by {metric} for {fyt}.",
                            "Rank {segt} firms by {metric} in {fyt}: top {n}."],
           "SELECT f.symbol, f.value FROM quant.financials f JOIN quant.companies c ON c.symbol = f.symbol "
           "WHERE c.segment = '{seg}' AND f.metric = '{m}' AND f.period_type = 'annual' AND f.fiscal_year = {fy} "
           "ORDER BY f.value DESC LIMIT {n}", s_rank, 2),
    Family("segment_total", ["What was the combined {metric} of all {segt} companies in {fyt}?",
                             "Total {metric} across {segt} companies for {fyt}?",
                             "Add up {metric} for the {segt} segment in {fyt}.",
                             "Sum of {segt} {metric}, {fyt}?"],
           "SELECT round(sum(f.value), 2) AS total FROM quant.financials f JOIN quant.companies c "
           "ON c.symbol = f.symbol WHERE c.segment = '{seg}' AND f.metric = '{m}' AND f.period_type = 'annual' "
           "AND f.fiscal_year = {fy}", s_all_year, 1),
    Family("loss_makers", ["Which companies reported a net loss in {fyt}?", "List the loss-making companies in {fyt}.",
                           "Which companies had negative net profit for {fyt}?", "Net loss companies, {fyt}?"],
           "SELECT symbol, value FROM quant.financials WHERE metric = 'net_profit' AND period_type = 'annual' "
           "AND fiscal_year = {fy} AND value < 0 ORDER BY value", s_all_year, 0.7),
    Family("fastest_growth", ["Which {segt} company grew {metric} fastest in {fyt}?",
                              "Who had the highest year-on-year {metric} growth among {segt} companies in {fyt}?",
                              "Find the {segt} company with the biggest {metric} growth in {fyt}.",
                              "Fastest {metric} growth in {segt}, {fyt}?"],
           "SELECT c.symbol, round(100 * (c.value - p.value) / abs(p.value), 2) AS growth_pct "
           "FROM quant.financials c JOIN quant.financials p ON p.symbol = c.symbol AND p.metric = c.metric "
           "AND p.period_type = 'annual' AND p.fiscal_year = c.fiscal_year - 1 JOIN quant.companies k "
           "ON k.symbol = c.symbol WHERE k.segment = '{seg}' AND c.metric = '{m}' AND c.period_type = 'annual' "
           "AND c.fiscal_year = {fy} ORDER BY growth_pct DESC LIMIT 1", s_all_year, 1.5),
    Family("trend", ["Show {co}'s {metric} from FY{y0} to FY{y1}.", "How did {co}'s {metric} evolve between FY{y0} and FY{y1}?",
                     "List {co}'s yearly {metric}, FY{y0} through FY{y1}.", "{co} {metric} trend FY{y0}-FY{y1}?"],
           "SELECT fiscal_year, value FROM quant.financials WHERE symbol = '{s}' AND metric = '{m}' "
           "AND period_type = 'annual' AND fiscal_year BETWEEN {y0} AND {y1} ORDER BY fiscal_year", s_trend, 1.5),
    Family("fy_from_quarters", ["What is the sum of {co}'s four quarterly {metric} figures for {fyt}?",
                                "Add up {co}'s quarterly {metric} in {fyt}.",
                                "Total of {co}'s Q1 to Q4 {metric} for {fyt}?",
                                "{co} quarterly {metric} summed over {fyt}?"],
           "SELECT round(sum(value), 2) AS total, count(*) AS quarters FROM quant.financials WHERE symbol = '{s}' "
           "AND metric = '{m}' AND period_type = 'quarter' AND fiscal_year = {fy}", s_annual(["revenue", "net_profit"]), 1),
    Family("best_quarter", ["In which quarter did {co} report its highest {metric}?",
                            "What was {co}'s best quarter ever for {metric}?",
                            "Find the quarter with {co}'s record {metric}.", "{co} peak quarterly {metric}?"],
           "SELECT fiscal_year, fiscal_quarter, value FROM quant.financials WHERE symbol = '{s}' AND metric = '{m}' "
           "AND period_type = 'quarter' ORDER BY value DESC LIMIT 1", s_best_quarter, 0.7),
    Family("debt_equity", ["What was {co}'s debt-to-equity ratio in {fyt}?", "Compute {co}'s debt to equity for {fyt}.",
                           "How leveraged was {co} in {fyt} (total debt / total equity)?", "{co} D/E, {fyt}?"],
           "SELECT round(d.value / e.value, 3) AS debt_to_equity FROM quant.financials d JOIN quant.financials e "
           "ON e.symbol = d.symbol AND e.period_type = 'annual' AND e.fiscal_year = d.fiscal_year "
           "AND e.metric = 'total_equity' WHERE d.symbol = '{s}' AND d.metric = 'total_debt' "
           "AND d.period_type = 'annual' AND d.fiscal_year = {fy}", s_annual(["total_debt"]), 1),
    Family("roe", ["What was {co}'s return on equity in {fyt}?", "Compute {co}'s ROE for {fyt}.",
                   "What ROE did {co} earn in {fyt} (owners' profit / owners' equity)?", "{co} ROE {fyt}?"],
           "SELECT round(100 * p.value / e.value, 2) AS roe_pct FROM quant.financials p JOIN quant.financials e "
           "ON e.symbol = p.symbol AND e.period_type = 'annual' AND e.fiscal_year = p.fiscal_year "
           "AND e.metric = 'equity_owners' WHERE p.symbol = '{s}' AND p.metric = 'net_profit_owners' "
           "AND p.period_type = 'annual' AND p.fiscal_year = {fy}", s_annual(["equity_owners"]), 1),
    Family("close_on_date", ["What was {co}'s closing share price on {dt}?", "{co} stock close on {dt}?",
                             "At what price did {co} shares close on {dt}?", "Closing price of {co}, {dt}?"],
           "SELECT date, close FROM quant.prices WHERE symbol = '{s}' AND date <= '{d}' ORDER BY date DESC LIMIT 1",
           s_price_date, 1.5),
    Family("latest_close", ["What is {co}'s latest closing share price?", "Latest {co} share price?",
                            "Where did {co} stock last close?", "Most recent close for {co}?"],
           "SELECT date, close FROM quant.prices WHERE symbol = '{s}' ORDER BY date DESC LIMIT 1", s_company, 0.5),
    Family("calendar_return", ["What was {co}'s price return in calendar {y}?", "How much did {co} gain or lose in {y}, in percent?",
                               "Total return of {co} over {y} (adjusted prices)?", "{co} {y} return %?"],
           "WITH p AS (SELECT date, adj_close FROM quant.prices WHERE symbol = '{s}' AND date BETWEEN '{y}-01-01' "
           "AND '{y}-12-31') SELECT round(100 * ((SELECT adj_close FROM p ORDER BY date DESC LIMIT 1) / "
           "(SELECT adj_close FROM p ORDER BY date LIMIT 1) - 1), 2) AS return_pct", s_price_year, 1.5),
    Family("high_low", ["What were {co}'s highest and lowest prices in the year up to {d1t}?",
                        "{co} 52-week high and low as of {d1t}?",
                        "Give the one-year trading range of {co} ending {d1t}.", "{co} high/low, year to {d1t}?"],
           "SELECT max(high) AS high, min(low) AS low FROM quant.prices WHERE symbol = '{s}' "
           "AND date > '{d0}' AND date <= '{d1}'", s_price_window, 1),
    Family("promoter_at", ["What was the promoter holding in {co} at the quarter ended {qet}?",
                           "Promoter shareholding of {co} as of {qet}?",
                           "How much of {co} did promoters own on {qet}, in percent?", "{co} promoter % on {qet}?"],
           "SELECT promoter_pct FROM quant.shareholding WHERE symbol = '{s}' AND quarter_end = '{qe}'", s_shp, 1.2),
    Family("promoter_latest", ["What is the latest promoter holding in {co}?", "How much do promoters currently own in {co}?",
                               "Most recent promoter shareholding for {co}?", "{co} promoter stake now?"],
           "SELECT quarter_end, promoter_pct FROM quant.shareholding WHERE symbol = '{s}' "
           "AND promoter_pct IS NOT NULL ORDER BY quarter_end DESC LIMIT 1", s_company, 0.6),
    Family("promoter_change", ["How did promoter holding in {co} change between {q0t} and {q1t}?",
                               "By how many percentage points did {co}'s promoter stake move from {q0t} to {q1t}?",
                               "Change in {co} promoter shareholding, {q0t} to {q1t}?",
                               "{co} promoter % then ({q0t}) vs later ({q1t})?"],
           "SELECT round(b.promoter_pct - a.promoter_pct, 2) AS change_pp FROM quant.shareholding a "
           "JOIN quant.shareholding b ON b.symbol = a.symbol WHERE a.symbol = '{s}' AND a.quarter_end = '{q0}' "
           "AND b.quarter_end = '{q1}'", s_shp_change, 1),
    Family("encumbered_now", ["Which companies have promoter shares pledged or encumbered in their latest filing?",
                              "List companies whose promoters declared a pledge or encumbrance in the most recent quarter.",
                              "Are any promoters currently pledging shares? Which companies?",
                              "Companies with promoter encumbrance, latest quarter?"],
           "SELECT s.symbol FROM quant.shareholding s WHERE s.quarter_end = (SELECT max(quarter_end) "
           "FROM quant.shareholding t WHERE t.symbol = s.symbol) AND (s.promoter_pledged OR s.promoter_ndu "
           "OR s.promoter_other_encumbrance)", lambda rng, P: {}, 0.15),
    Family("auditor", ["Who audited {co}'s accounts for {fyt}?", "Name {co}'s statutory auditor for {fyt}.",
                       "Which audit firm signed {co}'s {fyt} audit report?", "{co} auditor {fyt}?"],
           "SELECT auditor_firm, opinion FROM quant.audit_reports WHERE symbol = '{s}' AND fiscal_year = {fy} "
           "ORDER BY consolidated DESC LIMIT 1", s_audit, 1.2),
    Family("events", ["How many {tt} has {co} filed?", "Count {co}'s {tt} on record.",
                      "Number of {tt} for {co}?", "{co}: how many {tt}?"],
           "SELECT count(*) AS n FROM quant.governance_events WHERE symbol = '{s}' AND event_type = '{t}'", s_event, 0.8),
    Family("segment_members", ["Which companies are in the {segt} segment?", "List the {segt} companies.",
                               "Name all {segt} companies covered.", "{segt} companies?"],
           "SELECT symbol, name FROM quant.companies WHERE segment = '{seg}' ORDER BY symbol", s_segment, 0.2),
]


def banned_company_years(files=EVAL_FILES) -> set[tuple[str, int]]:
    """(symbol, fiscal year) of every eval question: never used for training or dev pairs (rule 5)."""
    out = set()
    for f in files:
        for r in csv.DictReader(open(f, encoding="utf-8")):
            m = re.match(r"FY(\d{4})", r.get("fiscal_period") or "")
            if not m:
                continue
            for s in filter(None, (r.get("symbol") or "").split(";")):
                out.add((s.strip(), int(m.group(1))))
    return out


def eval_questions(files=EVAL_FILES) -> list[str]:
    return [r["question"] for f in files for r in csv.DictReader(open(f, encoding="utf-8"))]


def touches(sql: str, segment: dict[str, str]) -> set[tuple[str, int]]:
    """Every (company, fiscal year) a SQL statement can read, including the prior year of a growth join and the
    fiscal years of any dates. Queries without a company literal touch every company (of the named segment)."""
    syms = {x for x in re.findall(r"'([A-Z_]{2,})'", sql) if x in segment}
    seg = re.search(r"segment = '([^']+)'", sql)
    if not syms:
        syms = {x for x, g in segment.items() if not seg or g == seg.group(1)}
    years = {int(y) for y in re.findall(r"fiscal_year = (\d{4})", sql)}
    if m := re.search(r"fiscal_year BETWEEN (\d{4}) AND (\d{4})", sql):
        years |= set(range(int(m.group(1)), int(m.group(2)) + 1))
    if re.search(r"fiscal_year = c\.fiscal_year - 1|fiscal_year - 1 AND", sql):
        years |= {y - 1 for y in years}
    if "fiscal_quarter - 1" in sql:
        years |= {y - 1 for y in years}                   # Q1's previous quarter is last year's Q4
    years |= {fy_of(date.fromisoformat(d)) for d in re.findall(r"'(\d{4}-\d{2}-\d{2})'", sql)}
    return {(x, y) for x in syms for y in years}


def words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def near_duplicate(q: str, others: list[str], threshold: float = 0.8) -> bool:
    w = words(q)
    return any(len(w & words(o)) / max(1, len(w | words(o))) >= threshold for o in others)


def generate(conn, n_train: int, n_dev: int, seed: int) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    banned = banned_company_years()
    P = Pools(conn, banned)
    evalq = eval_questions()
    total_w = sum(f.weight for f in FAMILIES)
    seen_sql: set[str] = set()
    out = {"train": [], "dev": []}
    for split, n in (("train", n_train), ("dev", n_dev)):        # dev never repeats a training SQL
        for fam in FAMILIES:
            want = max(1, round(n * fam.weight / total_w))
            got, tries = 0, 0
            while got < want and tries < want * 40:
                tries += 1
                slots = fam.sample(rng, P)
                if slots is None:
                    continue
                sql = fam.sql.format(**slots)
                if sql in seen_sql or touches(sql, P.segment) & banned:
                    continue
                ph = fam.phrasings[-1:] if split == "dev" else fam.phrasings[:-1]
                question = rng.choice(ph).format(**slots)
                question = re.sub(r"(?<=s)'s\b", "'", question[0].upper() + question[1:])    # Systems's -> Systems'
                if near_duplicate(question, evalq):
                    continue
                try:
                    res = run_sql(conn, sql)
                except Exception:                                       # noqa: BLE001 - a bad sample, not a bug
                    continue
                if not res.rows or any(v is None for v in res.rows[0]):
                    continue
                seen_sql.add(sql)
                out[split].append({"id": f"{split}-{len(out[split]) + 1:04d}", "family": fam.name, "question": question,
                                   "sql": sql, "result_rows": len(res.rows), "result_columns": res.columns})
                got += 1
    return out["train"], out["dev"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=int, default=1000)
    ap.add_argument("--dev", type=int, default=150)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    with get_engine().connect() as conn:
        train, dev = generate(conn, a.train, a.dev, a.seed)
    system = schema_prompt()
    for path, sft, rows in ((OUT_TRAIN, SFT["train"], train), (OUT_DEV, SFT["dev"], dev)):
        with open(path, "w", encoding="utf-8", newline="\n") as f, open(sft, "w", encoding="utf-8", newline="\n") as g:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                g.write(json.dumps({"id": r["id"], "messages": [
                    {"role": "system", "content": system}, {"role": "user", "content": r["question"]},
                    {"role": "assistant", "content": r["sql"]}]}, ensure_ascii=False) + "\n")
    from collections import Counter
    print(f"train {len(train)}, dev {len(dev)}")
    print("train by family:", dict(Counter(r["family"] for r in train)))
    print("dev by family:", dict(Counter(r["family"] for r in dev)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
