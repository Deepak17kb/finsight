# Design decisions

## ADR-001 — Bitemporal fact model (2026-11-25)

**Context.** Predictive models and event studies must only see figures that
were public on the prediction date (CLAUDE.md hard rule 4). Indian companies
restate prior-period figures, and the same figure arrives from several
sources (XBRL, annual-report PDF, yfinance).

**Decision.** `financial_facts` stores one row per *version* of a figure, with
two time axes:

| Column | Axis | Meaning |
|---|---|---|
| `valid_from`, `valid_to` | valid time | Fiscal period the figure describes (FY2026 Q1 = 2025-04-01..2025-06-30). Derived from `fiscal_year`/`fiscal_quarter`, never typed by hand. |
| `known_at` | knowledge time (start) | Date the figure became public. |
| `superseded_at` | knowledge time (end) | Date a restatement replaced it. `NULL` = current version. |
| `recorded_at` | system time | When FinSight ingested it (audit only). |

"As known on date *d*" = `known_at <= d AND (superseded_at IS NULL OR superseded_at > d)`,
available as Python `finsight.facts.as_of(stmt, d)` and SQL `facts_as_of(d)`.

**Write rules** (`upsert_fact`), per key *(symbol, metric, period, consolidated, source)*:

| Incoming vs current version | Result |
|---|---|
| No current version | `inserted` |
| Same value, same or later `known_at` | `unchanged` (keeps the earliest `known_at`) |
| Same value, earlier `known_at`, no predecessor | `backdated` (`known_at` moved earlier) |
| Different value, later `known_at` | `restated`: old row gets `superseded_at`, new row inserted |
| Different value, same/earlier `known_at` | `conflict`: nothing written, row in `data_quality_flags` |

A partial unique index guarantees at most one current version per key.
Sources are separate versions on purpose; readers pick xbrl > pdf > yfinance
and the Phase 1 cross-checker flags disagreements.

**Guards.** `Fact` rejects `known_at <= period end` (a result cannot be public
before its period closes) and unknown metric names (`finsight/metrics.py`).

**Known limitation.** `known_at` is a DATE. Results are often announced
during or after market hours, so for "before the announcement" use
`as_of(d - 1 day)`. Revisit if intraday event studies are needed.

## ADR-002 — Project environment (2026-11-25)

- Python 3.11 venv at `.venv/` (via `uv`); system Python 3.14 is not used.
- PyTorch from the CUDA 12.8 wheel index, kept out of `pyproject.toml` so a
  plain install never swaps in the CPU build.
- Postgres 17 + pgvector 0.8 in Docker (`docker-compose.yml`).
- Tests use a throwaway `finsight_test` database; real data is never touched.

## ADR-003 — LTIMindtree ticker (2026-11-25)

`LTIM.NS` returns no data on Yahoo. `LTM.NS` ("LTM Limited", website ltm.com)
has history from 2016-07-21, the L&T Infotech listing date, so it was treated
as the same entity under a new name. Symbol stored as `LTM`. Deepak to confirm.
