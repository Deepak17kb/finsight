# FinSight

A multi-agent research copilot for Indian IT, AI and fintech companies. It
answers questions with **cited, verified numbers**, and it abstains when a
claim can't be verified. The full design is in [CLAUDE.md](CLAUDE.md).

> **Status:** **Phase 1 (data foundation) is complete.** Related-party transactions are deferred to Phase 4. Phase 2 (RAG + eval) starts once the hand-written eval set is in. The point-in-time
> fact store, the company universe and daily prices work end to end. XBRL
> ingestion is next. There are no measured results yet, so this README makes
> no performance claims.

## What works today

- **A point-in-time (bitemporal) fact store.** Every figure records the
  fiscal period it describes, the date it became public, and the date a
  restatement replaced it. `as_of(date)` returns what was actually known on
  that date, which prevents look-ahead bias in models. Design notes:
  [docs/decisions.md](docs/decisions.md).
- **The company universe.** 26 companies in 3 segments are listed in
  [config/companies.yaml](config/companies.yaml).
- **Daily prices** for all 26 companies and the NIFTY IT index, from FY2017
  onwards, loaded from yfinance into Postgres. Downloads are cached, the
  loader detects changes with SHA-256 and is safe to re-run, and a ticker
  that returns no data fails loudly.
- **A ratio engine** for operating/EBITDA/net margin, ROE (on average
  equity), debt/equity, YoY/QoQ growth and peer ranks within each segment.
- **Company financials from NSE XBRL filings.** 14,097 fact versions for
  all 26 companies, FY2018 to Q2 FY27. Each figure records the date NSE
  published it, and later revisions are kept as restatements. The parser
  handles two defects in NSE's own XBRL files (ADR-004).
- **Data-quality checks** (`scripts/check_xbrl.py`):

  | Check | Result |
  |---|---|
  | Total income = revenue + other income | 926 / 926 periods |
  | Four quarters add up to the annual figure | 137 / 141 company-years |

  The mismatches are logged in `data_quality_flags`. One is a merger
  restatement (LTIMindtree FY23). One is a 10× error in Paytm's own Q2 FY24
  XBRL filing, which is left as filed rather than hand-corrected, pending
  the PDF cross-check.
- **Annual-report PDF parsing and an XBRL-vs-PDF cross-check.** The
  consolidated P&L is found and validated in all 10 annual reports, and
  each figure is stored with its page number. The cross-check gives:

  | Check | Result |
  |---|---|
  | Figure pairs compared | 258 |
  | Exact matches | 225 |
  | Mismatches explained | 33 / 33 (0 left open) |

  What the 33 mismatches are:
  - **Classification differences** (both values correct): Persistent's
    employee-cost grouping, Paytm's PBT treatment of associates, BSE's
    investment income and Core Settlement Guarantee Fund contribution.
  - **Genuine restatements**: BSE regrouped its prior quarters, and Coforge
    restated after the Cigniti amalgamation. Readers keep one consistent
    version per period.
  - **Errors in the companies' own XBRL filings** (readers now use the PDF
    value): HCLTech FY24 owners' profit filed as 0, and Paytm FY24 EPS
    rounded to −22.00.
  - **Paytm's Q2 FY24 XBRL filing, 10× too small throughout**, confirmed
    from its results PDF. The filing is excluded, and figures with no
    clean PDF value are left missing rather than rescaled.
- **Governance data, point in time**, for all 26 companies:
  - quarterly promoter holding and pledge/encumbrance declarations;
  - promoter encumbrance from NSE's pledge database, cross-checked against
    each company's own filing (0 disagreements; only Mphasis's promoter
    has encumbered shares);
  - auditor firm and audit opinion for 431 results filings;
  - board size and independence (2025+);
  - 95 auditor-related events (resignations, changes, exchange
    clarifications).

  Related-party transactions are not covered yet, because NSE has no API
  for them.
- **Reader rules in SQL.** `headline_facts(date)` returns exactly what
  the Python readers return (verified on all data), so analysts and the
  future Quant Agent see the same numbers.
- **Price quality checks.** 58,193 rows: 0 invalid values, 0 gaps.
  `prices_clean` excludes one listing-day row that Yahoo never adjusted
  for a later bonus.
- **An eval-set template and validator** (`eval/`). Every answer's
  quote must actually appear on the cited page.
- **108 tests**, covering governance parsers and classifiers, as-of queries, restatements, XBRL parsing
  (including the NSE defects), PDF extraction (on synthetic PDFs: damaged
  glyphs, double-drawn text, OCR slips, note refs), cross-check rules and
  ratio edge cases.

## Setup (Windows)

```powershell
# 1. Python 3.11 env + PyTorch (CUDA) + project
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe torch --index-url https://download.pytorch.org/whl/cu128
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# 2. Secrets + database
copy .env.example .env          # then set POSTGRES_PASSWORD
docker compose up -d

# 3. Schema, companies, prices
.venv\Scripts\python.exe scripts\load_companies.py
.venv\Scripts\python.exe scripts\fetch_prices.py

# 4. Check everything
.venv\Scripts\python.exe scripts\check_setup.py
.venv\Scripts\python.exe -m pytest
```

## Layout

```
config/companies.yaml        company universe
sql/migrations/              schema (source of truth for DDL)
finsight/facts.py            bitemporal fact store: upsert_fact, as_of, facts_frame
finsight/fiscal.py           Indian fiscal calendar (Q1 = Apr–Jun)
finsight/ingest/             loaders (companies, prices, NSE XBRL, annual-report/results PDFs)
finsight/crosscheck.py       XBRL vs PDF cross-check -> data_quality_flags
config/known_data_issues.yaml reviewed explanations for data mismatches (data, not code)
finsight/analysis/ratios.py  ratio engine
scripts/                     check_setup, load_companies, fetch_prices
tests/                       pytest (uses a throwaway finsight_test DB)
```
