"""Load parsed documents into documents / doc_sections / doc_chunks (idempotent).

- Only companies with ``companies.doc_coverage = true`` may be loaded (CLAUDE.md §4).
- Same file + same sha256 + same chunker version = skipped.
- A changed file (or chunker version) becomes a new ``documents`` row; the old row
  is kept with ``is_current = false`` so audit trails can still resolve it.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, text

from finsight.config import ROOT
from finsight.rag.chunking import CHUNKER_VERSION, ParsedDoc


class NotCovered(ValueError):
    """Raised when asked to index documents for a company without doc_coverage."""


@dataclass
class LoadResult:
    status: str               # 'inserted' | 'unchanged' | 'replaced'
    doc_id: int
    n_chunks: int


def _rel(p) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()


def covered_symbols(conn: Connection) -> set[str]:
    return {r[0] for r in conn.execute(text("SELECT symbol FROM companies WHERE doc_coverage"))}


def load_document(conn: Connection, doc: ParsedDoc) -> LoadResult:
    cov = conn.execute(text("SELECT doc_coverage FROM companies WHERE symbol = :s"), {"s": doc.symbol}).scalar()
    if not cov:
        raise NotCovered(f"{doc.symbol} has doc_coverage = false (or is unknown); its documents are not indexed")
    path = _rel(doc.path)
    row = conn.execute(text("""
        SELECT doc_id, sha256, chunker_version FROM documents WHERE path = :p AND is_current
    """), {"p": path}).one_or_none()
    if row and row.sha256 == doc.sha256 and row.chunker_version == CHUNKER_VERSION:
        n = conn.execute(text("SELECT count(*) FROM doc_chunks WHERE doc_id = :d"), {"d": row.doc_id}).scalar()
        return LoadResult("unchanged", row.doc_id, n)
    if row:
        conn.execute(text("UPDATE documents SET is_current = false WHERE doc_id = :d"), {"d": row.doc_id})
    doc_id = conn.execute(text("""
        INSERT INTO documents (symbol, doc_type, fiscal_year, fiscal_quarter, path, sha256, n_pages,
                               known_at, known_at_basis, chunker_version)
        VALUES (:s, :t, :fy, :q, :p, :sha, :n, :k, :kb, :cv)
        ON CONFLICT (path, sha256, chunker_version) DO UPDATE SET is_current = true
        RETURNING doc_id
    """), dict(s=doc.symbol, t=doc.doc_type, fy=doc.fiscal_year, q=doc.fiscal_quarter, p=path, sha=doc.sha256,
               n=doc.n_pages, k=doc.known_at, kb=doc.known_at_basis, cv=CHUNKER_VERSION)).scalar()
    # A re-activated old version may still have its rows; rebuild them for consistency.
    conn.execute(text("DELETE FROM doc_sections WHERE doc_id = :d"), {"d": doc_id})
    sec_ids: dict[int, int] = {}
    for s in doc.sections:
        sec_ids[s.ord] = conn.execute(text("""
            INSERT INTO doc_sections (doc_id, ord, kind, heading, page_start, page_end)
            VALUES (:d, :o, :k, :h, :ps, :pe) RETURNING section_id
        """), dict(d=doc_id, o=s.ord, k=s.kind, h=s.heading, ps=s.page_start, pe=s.page_end)).scalar()
    conn.execute(text("DELETE FROM doc_chunks WHERE doc_id = :d"), {"d": doc_id})
    if doc.chunks:
        conn.execute(text("""
            INSERT INTO doc_chunks (doc_id, section_id, ord, page, chunk_type, speakers, text, n_words,
                                    injection_suspect)
            VALUES (:d, :sid, :o, :pg, :ct, :sp, :tx, :nw, :inj)
        """), [dict(d=doc_id, sid=sec_ids.get(c.section_ord), o=c.ord, pg=c.page, ct=c.chunk_type,
                    sp=c.speakers or None, tx=c.text, nw=c.n_words, inj=c.injection_suspect) for c in doc.chunks])
    return LoadResult("replaced" if row else "inserted", doc_id, len(doc.chunks))
