"""bge-small-en-v1.5 embeddings (384-d, L2-normalised -> cosine = dot product).

bge expects an instruction prefix on *queries* only, never on passages.
Passages are embedded with a short context header (document label + section or
speaker) because chunks are page-bounded and lose their surrounding context;
the stored ``text`` stays verbatim for citation.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from sqlalchemy import Connection, text

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
DIM = 384


@lru_cache(maxsize=1)
def get_model():
    import torch
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(EMBED_MODEL, device="cuda" if torch.cuda.is_available() else "cpu")


def embed_passages(texts: list[str], batch_size: int = 64) -> np.ndarray:
    return get_model().encode(texts, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False,
                              convert_to_numpy=True)


def embed_query(q: str) -> np.ndarray:
    return get_model().encode([QUERY_PREFIX + q], normalize_embeddings=True, convert_to_numpy=True)[0]


def to_pgvector(v) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def doc_label(doc_type: str, fy: int, q: int | None) -> str:
    return f"FY{fy} annual report" if doc_type == "annual_report" else f"Q{q} FY{fy} earnings call transcript"


def passage_text(company: str, label: str, heading: str | None, speakers: list[str] | None, body: str) -> str:
    ctx = f"{company} {label}"
    if speakers:
        ctx += f" | speaker: {', '.join(speakers)}"
    elif heading:
        ctx += f" | {heading}"
    return f"{ctx}\n{body}"


def embed_missing(conn: Connection, batch: int = 512, progress=None) -> int:
    """Embed every chunk whose embedding is missing or from another model. Returns the count."""
    done = 0
    while True:
        rows = conn.execute(text("""
            SELECT ch.chunk_id, co.name, d.doc_type, d.fiscal_year, d.fiscal_quarter, s.heading, ch.speakers, ch.text
            FROM doc_chunks ch
            JOIN documents d ON d.doc_id = ch.doc_id
            JOIN companies co ON co.symbol = d.symbol
            LEFT JOIN doc_sections s ON s.section_id = ch.section_id
            WHERE ch.embedding IS NULL OR ch.embed_model IS DISTINCT FROM :m
            ORDER BY ch.chunk_id LIMIT :n
        """), {"m": EMBED_MODEL, "n": batch}).all()
        if not rows:
            return done
        vecs = embed_passages([passage_text(r.name, doc_label(r.doc_type, r.fiscal_year, r.fiscal_quarter),
                                            r.heading, r.speakers, r.text) for r in rows])
        conn.execute(text("UPDATE doc_chunks SET embedding = CAST(:e AS vector), embed_model = :m WHERE chunk_id = :i"),
                     [{"e": to_pgvector(v), "m": EMBED_MODEL, "i": r.chunk_id} for r, v in zip(rows, vecs)])
        done += len(rows)
        if progress:
            progress(done)
