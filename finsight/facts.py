"""Bitemporal financial fact store.

Write path: ``upsert_fact`` (idempotent; handles restatements).
Read path:  ``as_of`` / ``facts_frame`` ("what was publicly known on date d?").

See docs/decisions.md (ADR-001) for the model and the edge-case rules.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal

import pandas as pd
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import Connection, Select, and_, func, insert, or_, select, text, update

from finsight.fiscal import period_bounds
from finsight.metrics import ALL_METRICS, UNITS
from finsight.schema import data_quality_flags, financial_facts

Source = Literal["xbrl", "pdf", "yfinance"]
PeriodType = Literal["quarter", "annual"]

# When several sources hold the same fact, readers prefer this order.
SOURCE_PRIORITY: dict[str, int] = {"xbrl": 0, "pdf": 1, "yfinance": 2}


class Fact(BaseModel):
    symbol: str
    metric: str
    period_type: PeriodType
    fiscal_year: int
    fiscal_quarter: int | None = None
    consolidated: bool = True
    value: Decimal
    unit: str | None = None
    known_at: date
    source: Source
    source_ref: str | None = None

    @field_validator("metric")
    @classmethod
    def _known_metric(cls, v: str) -> str:
        if v not in ALL_METRICS:
            raise ValueError(f"unknown metric {v!r}; add it to finsight/metrics.py first")
        return v

    @model_validator(mode="after")
    def _check(self) -> "Fact":
        if (self.period_type == "quarter") != (self.fiscal_quarter is not None):
            raise ValueError("fiscal_quarter is required for quarter facts and forbidden for annual facts")
        if self.unit is None:
            self.unit = UNITS[self.metric]
        _, end = self.period
        if self.known_at <= end:
            raise ValueError(
                f"known_at {self.known_at} is not after the period end {end}: "
                "a reported figure cannot be public before its period closes"
            )
        return self

    @property
    def period(self) -> tuple[date, date]:
        return period_bounds(self.fiscal_year, self.fiscal_quarter)


class UpsertResult(str, Enum):
    INSERTED = "inserted"      # first version of this fact
    UNCHANGED = "unchanged"    # same value already current (idempotent re-load)
    RESTATED = "restated"      # new value, later known_at: old version superseded
    BACKDATED = "backdated"    # same value seen earlier than recorded: known_at moved earlier
    CONFLICT = "conflict"      # contradicts history; nothing changed, data_quality_flags row written


def _key_clause(f: Fact):
    t = financial_facts.c
    quarter = t.fiscal_quarter.is_(None) if f.fiscal_quarter is None else t.fiscal_quarter == f.fiscal_quarter
    return and_(
        t.symbol == f.symbol,
        t.metric == f.metric,
        t.period_type == f.period_type,
        t.fiscal_year == f.fiscal_year,
        quarter,
        t.consolidated == f.consolidated,
        t.source == f.source,
    )


def _row_values(f: Fact) -> dict:
    start, end = f.period
    return {
        "symbol": f.symbol,
        "metric": f.metric,
        "period_type": f.period_type,
        "fiscal_year": f.fiscal_year,
        "fiscal_quarter": f.fiscal_quarter,
        "consolidated": f.consolidated,
        "value": f.value,
        "unit": f.unit,
        "valid_from": start,
        "valid_to": end,
        "known_at": f.known_at,
        "source": f.source,
        "source_ref": f.source_ref,
    }


def _flag_conflict(conn: Connection, f: Fact, current, reason: str) -> None:
    conn.execute(
        insert(data_quality_flags).values(
            symbol=f.symbol,
            metric=f.metric,
            period_type=f.period_type,
            fiscal_year=f.fiscal_year,
            fiscal_quarter=f.fiscal_quarter,
            flag_type="conflicting_version",
            value_a=current.value,
            source_a=current.source,
            ref_a=current.source_ref,
            value_b=f.value,
            source_b=f.source,
            ref_b=f.source_ref,
            details={
                "reason": reason,
                "current_known_at": str(current.known_at),
                "incoming_known_at": str(f.known_at),
                "consolidated": f.consolidated,
            },
        )
    )


def upsert_fact(conn: Connection, f: Fact, tolerance: Decimal = Decimal(0)) -> UpsertResult:
    """Write one fact version. Runs inside the caller's transaction.

    ``tolerance``: differences up to this amount count as the same value. Used
    for PDF figures, where the same number printed in Rs million one year and
    Rs crore the next differs only by rounding and is not a restatement.
    """
    t = financial_facts.c
    current = conn.execute(
        select(financial_facts).where(_key_clause(f), t.superseded_at.is_(None)).with_for_update()
    ).one_or_none()

    if current is None:
        conn.execute(insert(financial_facts).values(**_row_values(f)))
        return UpsertResult.INSERTED

    same_value = abs(Decimal(current.value) - f.value) <= tolerance and current.unit == f.unit

    if same_value:
        if f.known_at >= current.known_at:
            return UpsertResult.UNCHANGED
        # Same figure, but we now have evidence it was public earlier.
        has_predecessor = conn.execute(
            select(func.count()).select_from(financial_facts).where(
                _key_clause(f), t.superseded_at == current.known_at
            )
        ).scalar_one()
        if has_predecessor:
            _flag_conflict(conn, f, current, "earlier evidence for a value that was itself a restatement")
            return UpsertResult.CONFLICT
        conn.execute(
            update(financial_facts)
            .where(t.id == current.id)
            .values(known_at=f.known_at, source_ref=f.source_ref or current.source_ref)
        )
        return UpsertResult.BACKDATED

    if f.known_at > current.known_at:
        conn.execute(update(financial_facts).where(t.id == current.id).values(superseded_at=f.known_at))
        conn.execute(insert(financial_facts).values(**_row_values(f)))
        return UpsertResult.RESTATED

    _flag_conflict(
        conn, f, current, "different value with a known_at not later than the current version"
    )
    return UpsertResult.CONFLICT


def as_of(stmt: Select, on: date) -> Select:
    """Restrict a SELECT over financial_facts to versions publicly known on ``on``.

    Includes figures published on ``on`` itself. For "before the announcement"
    (event studies, predictions made at market open) pass ``on - 1 day``.
    """
    t = financial_facts.c
    return stmt.where(t.known_at <= on, or_(t.superseded_at.is_(None), t.superseded_at > on))


def facts_frame(
    conn: Connection,
    on: date,
    symbols: list[str] | None = None,
    metrics: list[str] | None = None,
    consolidated: bool | None = True,
    one_source: bool = True,
) -> pd.DataFrame:
    """Facts known on ``on`` as a long DataFrame.

    ``consolidated``: True / False selects that basis; None means "headline":
    consolidated where it exists, otherwise standalone (companies without
    subsidiaries only file standalone).

    With ``one_source`` (default), keeps one value per fact, preferring
    xbrl > pdf > yfinance. Disagreements between sources are the
    cross-checker's job (data_quality_flags), not the reader's.
    """
    t = financial_facts.c
    stmt = select(
        t.symbol, t.metric, t.period_type, t.fiscal_year, t.fiscal_quarter, t.consolidated,
        t.value, t.unit, t.valid_from, t.valid_to, t.known_at, t.source, t.source_ref,
    )
    if consolidated is not None:
        stmt = stmt.where(t.consolidated == consolidated)
    if symbols:
        stmt = stmt.where(t.symbol.in_(symbols))
    if metrics:
        stmt = stmt.where(t.metric.in_(metrics))
    df = pd.DataFrame(conn.execute(as_of(stmt, on)).mappings().all())
    if df.empty:
        return pd.DataFrame(columns=[c.name for c in stmt.selected_columns])
    df["value"] = df["value"].astype(float)
    key = ["symbol", "metric", "period_type", "fiscal_year", "fiscal_quarter"]
    if consolidated is None:
        # headline basis: per symbol, consolidated if that company files it at all
        has_consol = set(df.loc[df["consolidated"], "symbol"])
        df = df[df["consolidated"] | ~df["symbol"].isin(has_consol)]
    # Reviewed-unreliable XBRL values (flag_type 'xbrl_suspect', e.g. a filing with a
    # units slip) are dropped: missing is better than wrong. A PDF value, if any, remains.
    suspect = conn.execute(text(
        "SELECT symbol, metric, period_type, fiscal_year, COALESCE(fiscal_quarter, 0) FROM data_quality_flags "
        "WHERE flag_type = 'xbrl_suspect' AND details->>'prefer' = 'exclude'"
    )).all()
    if suspect:
        bad = {(s, m, pt, int(fy), int(fq)) for s, m, pt, fy, fq in suspect}
        keys = pd.Series(list(zip(df.symbol, df.metric, df.period_type, df.fiscal_year.astype(int),
                                  df.fiscal_quarter.fillna(0).astype(int))), index=df.index)
        df = df[~(keys.map(lambda k: k in bad) & (df["source"] == "xbrl"))]
    if one_source:
        df["_prio"] = df["source"].map(SOURCE_PRIORITY)
        # The cross-check marks single facts whose XBRL value is a units slip
        # (prefer='pdf'); for exactly those keys the PDF value is read instead.
        prefer_pdf = conn.execute(text(
            "SELECT symbol, metric, period_type, fiscal_year, COALESCE(fiscal_quarter, 0) FROM data_quality_flags "
            "WHERE flag_type = 'xbrl_pdf_mismatch' AND details->>'prefer' = 'pdf'"
        )).all()
        if prefer_pdf:
            keys = {(s, m, pt, int(fy), int(fq)) for s, m, pt, fy, fq in prefer_pdf}
            row_keys = list(zip(df.symbol, df.metric, df.period_type, df.fiscal_year.astype(int),
                                df.fiscal_quarter.fillna(0).astype(int)))
            hit = pd.Series([k in keys for k in row_keys], index=df.index)
            df.loc[hit & (df["source"] == "pdf"), "_prio"] = -1
        df = (
            df.sort_values("_prio")
            .drop_duplicates(subset=key, keep="first")
            .drop(columns="_prio")
        )
    return df.sort_values(["symbol", "metric", "fiscal_year", "fiscal_quarter"], na_position="first").reset_index(drop=True)
