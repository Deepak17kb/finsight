"""Build the RAG document index: chunk the PDFs of doc-coverage companies, load, embed, index terms.

Idempotent: unchanged files (same sha256 + chunker version) are skipped before parsing,
and only chunks without an up-to-date embedding are embedded.

Usage:
    .venv\\Scripts\\python.exe scripts\\build_doc_index.py            # all covered companies
    .venv\\Scripts\\python.exe scripts\\build_doc_index.py --symbols TCS INFY
    .venv\\Scripts\\python.exe scripts\\build_doc_index.py --reset    # drop and rebuild the index
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from finsight.config import DATA_DIR  # noqa: E402
from finsight.db import get_engine  # noqa: E402
from finsight.ingest.runs import record_run  # noqa: E402
from finsight.migrate import apply_migrations  # noqa: E402
from finsight.rag.chunking import CHUNKER_VERSION, document_paths, parse_document, reconcile_roles  # noqa: E402
from finsight.rag.embed import EMBED_MODEL, embed_missing  # noqa: E402
from finsight.rag.store import covered_symbols, load_document, refresh_bm25  # noqa: E402

LOADER = "doc_index"


def _known_roles(conn) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for sym, name, role in conn.execute(text("""
            SELECT d.symbol, s.heading, mode() WITHIN GROUP (ORDER BY s.role)
            FROM doc_sections s JOIN documents d USING (doc_id)
            WHERE d.is_current AND d.chunker_version = :v AND s.role IS NOT NULL GROUP BY 1, 2"""), {"v": CHUNKER_VERSION}):
        out.setdefault(sym, {})[name] = role
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*")
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    eng = get_engine()
    apply_migrations(eng)
    with eng.begin() as c:
        covered = covered_symbols(c)
        if args.reset:
            c.execute(text("TRUNCATE documents RESTART IDENTITY CASCADE"))
            print("index reset")
        prior = _known_roles(c)
    wanted = set(args.symbols) if args.symbols else covered
    if wanted - covered:
        print(f"not indexed (doc_coverage = false): {sorted(wanted - covered)}")
    t0 = time.time()
    totals: dict[str, int] = {}
    parsed = []
    for path in document_paths(DATA_DIR / "pdfs", wanted & covered):
        rel = path.relative_to(DATA_DIR.parent).as_posix()
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        with eng.connect() as c:                          # skip parsing unchanged files
            same = c.execute(text("""SELECT 1 FROM documents WHERE path = :p AND sha256 = :s
                                      AND chunker_version = :v AND is_current"""),
                             {"p": rel, "s": sha, "v": CHUNKER_VERSION}).first()
        if same:
            totals["unchanged"] = totals.get("unchanged", 0) + 1
        else:
            parsed.append((rel, parse_document(path)))
    print(f"parsed {len(parsed)} documents ({time.time() - t0:.0f}s); speaker roles filled from other transcripts: "
          f"{reconcile_roles([d for _, d in parsed], prior)}")
    for rel, doc in parsed:
        with eng.begin() as c:
            res = load_document(c, doc)
            record_run(c, LOADER, rel, "ok", f"{doc.sha256}|chunker={CHUNKER_VERSION}", rows_written=res.n_chunks,
                       details={"status": res.status, "tables": res.n_tables})
        totals[res.status] = totals.get(res.status, 0) + 1
        print(f"  {res.status:9s} {doc.symbol:10s} {doc.label:26s} chunks={res.n_chunks:5d} tables={res.n_tables:4d} "
              f"public={doc.known_at} ({doc.known_at_basis})")
    print(f"documents: {totals}  ({time.time() - t0:.0f}s)")
    t1 = time.time()
    with eng.begin() as c:
        n = embed_missing(c)
    print(f"embedded {n} chunks with {EMBED_MODEL} ({time.time() - t1:.0f}s)")
    if parsed or n:
        t2 = time.time()
        with eng.begin() as c:
            m = refresh_bm25(c)
        print(f"BM25 statistics over {m} chunks ({time.time() - t2:.0f}s)")
        with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            for t in ("doc_chunks", "doc_chunk_terms", "bm25_terms", "bm25_chunks", "doc_tables", "doc_table_rows"):
                c.execute(text(f"VACUUM ANALYZE {t}"))
    with eng.connect() as c:
        r = c.execute(text("""
            SELECT count(DISTINCT doc_id) docs, count(*) chunks, count(embedding) embedded, max(n_tokens) max_tokens,
                   sum((chunk_type = 'table')::int) tables, sum(injection_suspect::int) injection
            FROM rag_chunks
        """)).one()
        t = c.execute(text("""SELECT count(DISTINCT t.table_id), count(*) FROM doc_tables t JOIN documents d USING (doc_id)
                              JOIN doc_table_rows r USING (table_id) WHERE d.is_current""")).one()
    print(f"index: {r.docs} documents, {r.chunks} chunks (max {r.max_tokens} tokens), {r.embedded} embedded, "
          f"{r.tables} table chunks from {t[0]} tables / {t[1]} rows, {r.injection} injection-suspect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
