"""Cross-encoder reranking with bge-reranker-base (MIT licence), on the GPU when there is one.

The reranker reads question and passage together, so it judges relevance far better
than comparing two separate vectors, but it is too slow to run on the whole index.
It therefore reorders the candidates the first stage found.
"""

from __future__ import annotations

import os
from functools import lru_cache

from finsight.rag.embed import passage_text
from finsight.rag.retrieval import Hit

BASE_RERANK_MODEL = "BAAI/bge-reranker-base"
RERANK_MODEL = os.getenv("FINSIGHT_RERANK_MODEL", BASE_RERANK_MODEL)    # a fine-tuned copy can be selected (Phase 3)
MAX_LENGTH = 512


@lru_cache(maxsize=1)
def get_reranker():
    import torch
    from sentence_transformers import CrossEncoder

    cuda = torch.cuda.is_available()
    return CrossEncoder(RERANK_MODEL, max_length=MAX_LENGTH, device="cuda" if cuda else "cpu",
                        model_kwargs={"dtype": torch.float16} if cuda else {})


def scores(query: str, hits: list[Hit], batch_size: int = 32) -> list[float]:
    """Relevance probability (0..1) of each hit for the query."""
    if not hits:
        return []
    import torch

    out = get_reranker().predict([(query, passage_text(h.context, h.text)) for h in hits], batch_size=batch_size,
                                 activation_fn=torch.nn.Sigmoid(), show_progress_bar=False)
    return [float(x) for x in out]


def rerank(query: str, hits: list[Hit], k: int | None = None) -> list[Hit]:
    ranked = sorted(zip(scores(query, hits), hits), key=lambda sh: (-sh[0], sh[1].chunk_id))
    out = [h.model_copy(update={"score": s}) for s, h in ranked]
    return out[:k] if k else out
