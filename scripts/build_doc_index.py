"""Build the RAG document index: chunk the PDFs of doc-coverage companies, load, embed.

Idempotent: unchanged files (same sha256 + chunker version) are skipped, and only
chunks without an up-to-date embedding are embedded.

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
from finsight.rag.chunking import CHUNKER_VERSION, document_paths, parse_document  # noqa: E402
from finsight.rag.embed import EMBED_MODEL, embed_missing  # noqa: E402
from finsight.rag.store import covered_symbols, load_document  # noqa: E402

LOADER = "doc_index"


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
    wanted = set(args.symbols) if args.symbols else covered
    skipped = wanted - covered
    if skipped:
        print(f"not indexed (doc_coverage = false): {sorted(skipped)}")
    t0 = time.time()
    totals: dict[str, int] = {}
    for path in document_paths(DATA_DIR / "pdfs", wanted & covered):
        rel = path.relative_to(DATA_DIR.parent).as_posix()
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        with eng.connect() as c:                          # skip parsing unchanged files
            same = c.execute(text("""SELECT 1 FROM documents WHERE path = :p AND sha256 = :s
                                      AND chunker_version = :v AND is_current"""),
                             {"p": rel, "s": sha, "v": CHUNKER_VERSION}).first()
        if same:
            totals["unchanged"] = totals.get("unchanged", 0) + 1
            continue
        doc = parse_document(path)
        with eng.begin() as c:
            res = load_document(c, doc)
            record_run(c, LOADER, path.relative_to(DATA_DIR.parent).as_posix(),
                       "skipped_unchanged" if res.status == "unchanged" else "ok",
                       f"{doc.sha256}|chunker={CHUNKER_VERSION}",
                       rows_written=0 if res.status == "unchanged" else res.n_chunks, details={"status": res.status})
        totals[res.status] = totals.get(res.status, 0) + 1
        print(f"  {res.status:9s} {doc.symbol:10s} {doc.label:30s} chunks={res.n_chunks:5d} known_at={doc.known_at} ({doc.known_at_basis})")
    print(f"documents: {totals}  ({time.time() - t0:.0f}s)")
    t1 = time.time()
    with eng.begin() as c:
        n = embed_missing(c, progress=lambda d: print(f"  embedded {d}", end="\r"))
    print(f"embedded {n} chunks with {EMBED_MODEL} ({time.time() - t1:.0f}s)          ")
    with eng.connect() as c:
        r = c.execute(text("""
            SELECT count(DISTINCT doc_id) docs, count(*) chunks, count(embedding) embedded,
                   sum((chunk_type = 'table')::int) tables, sum(injection_suspect::int) injection
            FROM rag_chunks
        """)).one()
    print(f"index: {r.docs} documents, {r.chunks} chunks, {r.embedded} embedded, {r.tables} table chunks, "
          f"{r.injection} injection-suspect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
