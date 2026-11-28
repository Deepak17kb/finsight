"""Retrieval over the document index: dense, BM25 (Postgres full-text) and hybrid (RRF).

Coverage rule (CLAUDE.md §4), enforced here from ``companies.doc_coverage`` and
never from an LLM's judgement: a company without documents gets an explicit
``no_documents`` reason. It never gets the nearest chunk from another company.

Point in time: ``as_of`` keeps only documents public on that date (``known_at``).
"""

from __future__ import annotations

from datetime import date
from typing import Callable, Literal

from pydantic import BaseModel
from sqlalchemy import Connection, text

from finsight.rag.embed import embed_query, to_pgvector

Method = Literal["dense", "bm25", "hybrid"]
RRF_K = 60          # standard RRF constant (Cormack et al. 2009); not tuned
CANDIDATES = 50     # per-retriever candidate depth before fusion


class Hit(BaseModel):
    chunk_id: int
    symbol: str
    doc_type: str
    fiscal_year: int
    fiscal_quarter: int | None
    path: str
    page: int
    section: str | None
    speakers: list[str] | None
    text: str
    score: float
    doc_sha256: str
    injection_suspect: bool

    @property
    def citation(self) -> str:
        return f"{self.path}#page={self.page}"


class NoDocuments(BaseModel):
    symbol: str
    reason: str


class RetrievalResult(BaseModel):
    status: Literal["ok", "no_documents"]
    method: Method
    hits: list[Hit] = []
    not_covered: list[NoDocuments] = []


def no_documents_reason(name: str) -> str:
    return (f"FinSight has financial and governance data for {name} but no annual reports or call "
            "transcripts, so it cannot answer document or management-commentary questions about it.")


_FIELDS = """chunk_id, symbol, doc_type, fiscal_year, fiscal_quarter, path, page, section_heading AS section,
             speakers, text, doc_sha256, injection_suspect"""


def _filters(symbols: list[str], as_of: date | None, doc_types: list[str] | None) -> tuple[str, dict]:
    where, params = ["symbol = ANY(:syms)"], {"syms": symbols}
    if as_of:
        where.append("known_at <= :as_of")
        params["as_of"] = as_of
    if doc_types:
        where.append("doc_type = ANY(:dts)")
        params["dts"] = doc_types
    return " AND ".join(where), params


def _dense(conn: Connection, qvec, where: str, params: dict, k: int) -> list[dict]:
    conn.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    conn.execute(text("SET LOCAL hnsw.ef_search = 200"))
    rows = conn.execute(text(f"""
        SELECT {_FIELDS}, 1 - (embedding <=> CAST(:q AS vector)) AS score
        FROM rag_chunks WHERE {where} AND embedding IS NOT NULL
        ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k
    """), params | {"q": to_pgvector(qvec), "k": k}).mappings().all()
    return [dict(r) for r in rows]


def _bm25(conn: Connection, query: str, where: str, params: dict, k: int) -> list[dict]:
    """Postgres full-text with OR semantics (any query term may match), ranked by ts_rank_cd
    with length normalisation. Not true BM25, but the standard Postgres stand-in."""
    rows = conn.execute(text(f"""
        WITH q AS (
            SELECT NULLIF(replace(plainto_tsquery('english', :qt)::text, ' & ', ' | '), '')::tsquery AS tq
        )
        SELECT {_FIELDS}, ts_rank_cd(tsv, q.tq, 1) AS score
        FROM rag_chunks, q
        WHERE {where} AND q.tq IS NOT NULL AND tsv @@ q.tq
        ORDER BY score DESC, chunk_id LIMIT :k
    """), params | {"qt": query, "k": k}).mappings().all()
    return [dict(r) for r in rows]


def rrf(*ranked: list[dict], k: int = RRF_K) -> list[dict]:
    """Reciprocal Rank Fusion: score = sum over lists of 1 / (k + rank)."""
    scores: dict[int, float] = {}
    rows: dict[int, dict] = {}
    for lst in ranked:
        for rank, r in enumerate(lst, start=1):
            scores[r["chunk_id"]] = scores.get(r["chunk_id"], 0.0) + 1.0 / (k + rank)
            rows.setdefault(r["chunk_id"], r)
    out = [rows[c] | {"score": s} for c, s in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))]
    return out


def retrieve(conn: Connection, query: str, symbols: list[str] | None = None, *, k: int = 10,
             method: Method = "dense", as_of: date | None = None, doc_types: list[str] | None = None,
             embed: Callable[[str], object] = embed_query) -> RetrievalResult:
    """Top-k chunks for ``query`` from the documents of ``symbols`` (default: every covered company)."""
    cos = {r.symbol: (r.name, r.doc_coverage) for r in conn.execute(text("SELECT symbol, name, doc_coverage FROM companies"))}
    if symbols is None:
        symbols = sorted(s for s, (_, cov) in cos.items() if cov)
    unknown = [s for s in symbols if s not in cos]
    if unknown:
        raise ValueError(f"unknown symbols: {unknown}")
    not_cov = [NoDocuments(symbol=s, reason=no_documents_reason(cos[s][0])) for s in symbols if not cos[s][1]]
    covered = [s for s in symbols if cos[s][1]]
    if not covered:
        return RetrievalResult(status="no_documents", method=method, not_covered=not_cov)

    where, params = _filters(covered, as_of, doc_types)
    if method == "dense":
        rows = _dense(conn, embed(query), where, params, k)
    elif method == "bm25":
        rows = _bm25(conn, query, where, params, k)
    elif method == "hybrid":
        rows = rrf(_dense(conn, embed(query), where, params, CANDIDATES),
                   _bm25(conn, query, where, params, CANDIDATES))[:k]
    else:
        raise ValueError(f"unknown method {method!r}")
    return RetrievalResult(status="ok", method=method, not_covered=not_cov,
                           hits=[Hit(**{**r, "score": float(r["score"])}) for r in rows])
