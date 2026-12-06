"""Phase 3: fine-tune the bge-small embedder on synthetic question -> passage pairs.

Training data: data/labels/embed_pairs.jsonl (scripts/make_embed_train.py; eval and dev pages excluded).
Loss: multiple-negatives ranking (in-batch negatives) + one hard negative per pair, mined with the base
model from the same company (a high-ranked chunk on a different page).
Selection: dense recall@5 on the development set after each epoch; the best epoch is kept.
Report: dense retrieval (oracle company routing, as in eval/run_eval.py) before/after on
  - the development set (used for selection, so optimistic), and
  - eval/questions_new.csv (held out; scored once at the end).

Usage: .venv\\Scripts\\python.exe scripts\\train_embedder.py [--epochs 3]
Writes models/bge-small-finsight/ and eval/results/<date>_embedder.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import torch
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finsight.db import get_engine  # noqa: E402
from finsight.rag.embed import QUERY_PREFIX, passage_text  # noqa: E402

BASE = "BAAI/bge-small-en-v1.5"
OUT = ROOT / "models" / "bge-small-finsight"
HP = dict(lr=2e-5, batch=32, warmup=0.1, scale=20.0, max_len=512, seed=0, neg_from=3, neg_to=30)


def load_corpus(conn) -> dict:
    """All indexed chunks; 'base_emb' = the index's own base-model vectors (same text, so no need to re-encode)."""
    rows = conn.execute(text("SELECT chunk_id, symbol, path, page, context, text, embed_model, embedding::text AS e "
                             "FROM rag_chunks ORDER BY chunk_id")).all()
    base = None
    if all(r.embed_model == BASE and r.e for r in rows):
        base = np.array([np.array(r.e.strip("[]").split(","), dtype=np.float32) for r in rows])
    return {"id": np.array([r.chunk_id for r in rows]), "symbol": np.array([r.symbol for r in rows]),
            "src": np.array([r.path.removeprefix("data/pdfs/") for r in rows]), "page": np.array([r.page for r in rows]),
            "passage": [passage_text(r.context, r.text) for r in rows], "base_emb": base}


def encode(model, texts: list[str], query: bool = False) -> np.ndarray:
    t = [QUERY_PREFIX + x for x in texts] if query else texts
    return model.encode(t, batch_size=64, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)


def ranks(model, corpus: dict, qs: list[dict], emb: np.ndarray | None = None) -> list[int | None]:
    """Rank of the first chunk on the gold page, searching only the question's company (top 20)."""
    emb = encode(model, corpus["passage"]) if emb is None else emb
    qe = encode(model, [q["question"] for q in qs], query=True)
    out = []
    for q, v in zip(qs, qe):
        idx = np.where(corpus["symbol"] == q["symbol"])[0]
        top = idx[np.argsort(-(emb[idx] @ v))[:20]]
        hit = [i for i, j in enumerate(top, 1) if corpus["src"][j] == q["source_file"] and corpus["page"][j] == q["page"]]
        out.append(hit[0] if hit else None)
    return out


def summary(rk: list[int | None]) -> dict:
    n = len(rk)
    at = lambda k: round(sum(1 for r in rk if r and r <= k) / n, 3)   # noqa: E731
    return {"n": n, "recall@1": at(1), "recall@5": at(5), "recall@20": at(20),
            "mrr@20": round(sum(1 / r for r in rk if r) / n, 3)}


def dev_questions() -> list[dict]:
    return [json.loads(x) for x in (ROOT / "eval" / "dev" / "synthetic_questions.jsonl").read_text(encoding="utf-8").splitlines()]


def heldout_questions() -> list[dict]:
    rows = csv.DictReader(open(ROOT / "eval" / "questions_new.csv", encoding="utf-8-sig"))
    out = []
    for r in rows:
        if r["answerable"] == "yes" and r["page"].strip().isdigit():
            out.append({"question": r["question"], "symbol": r["source_file"].split("/")[0],   # the cited company
                        "source_file": r["source_file"], "page": int(r["page"])})
    return out


def mine_negatives(model, corpus: dict, emb: np.ndarray, pairs: list[dict]) -> list[int | None]:
    """Index into corpus of one hard negative per pair (same company, different page, rank neg_from..neg_to)."""
    qe = encode(model, [p["question"] for p in pairs], query=True)
    rng = random.Random(HP["seed"])
    out = []
    for p, v in zip(pairs, qe):
        idx = np.where(corpus["symbol"] == p["symbol"])[0]
        top = idx[np.argsort(-(emb[idx] @ v))[:HP["neg_to"]]]
        cands = [j for j in top[HP["neg_from"]:] if not (corpus["src"][j] == p["source_file"] and corpus["page"][j] == p["page"])]
        out.append(rng.choice(cands[:5]) if cands else None)
    return out


def train(model, pairs: list[dict], pos: list[str], neg: list[str], epochs: int, on_epoch) -> None:
    dev = model.device
    opt = torch.optim.AdamW(model.parameters(), lr=HP["lr"])
    steps = epochs * -(-len(pairs) // HP["batch"])
    from transformers import get_linear_schedule_with_warmup
    sched = get_linear_schedule_with_warmup(opt, int(HP["warmup"] * steps), steps)
    scaler = torch.amp.GradScaler()
    rng = np.random.default_rng(HP["seed"])

    def emb(texts):
        f = {k: v.to(dev) for k, v in model.tokenize(texts).items() if torch.is_tensor(v)}
        return torch.nn.functional.normalize(model(f)["sentence_embedding"], dim=-1)

    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(pairs))
        for i in range(0, len(order), HP["batch"]):
            b = order[i:i + HP["batch"]]
            with torch.autocast("cuda", dtype=torch.float16):
                q = emb([QUERY_PREFIX + pairs[j]["question"] for j in b])
                d = emb([pos[j] for j in b] + [neg[j] for j in b])
                logits = HP["scale"] * q @ d.T            # each query: its positive, all other in-batch docs, hard negs
                loss = torch.nn.functional.cross_entropy(logits.float(), torch.arange(len(b), device=dev))
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
        model.eval()
        on_epoch(ep)


def main() -> int:
    from sentence_transformers import SentenceTransformer

    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=3)
    a = ap.parse_args()
    torch.manual_seed(HP["seed"])
    pairs = [json.loads(x) for x in (ROOT / "data" / "labels" / "embed_pairs.jsonl").read_text(encoding="utf-8").splitlines()]
    with get_engine().connect() as conn:
        corpus = load_corpus(conn)
    pos_of = dict(zip(corpus["id"].tolist(), corpus["passage"]))
    pairs = [p for p in pairs if p["chunk_id"] in pos_of]          # chunk ids change only on a re-index
    dev_q, held_q = dev_questions(), heldout_questions()

    model = SentenceTransformer(BASE, device="cuda")
    model.max_seq_length = HP["max_len"]
    base_emb = corpus["base_emb"] if corpus["base_emb"] is not None else encode(model, corpus["passage"])
    before = {"dev": summary(ranks(model, corpus, dev_q, base_emb)),
              "heldout_new": summary(ranks(model, corpus, held_q, base_emb))}
    print("base:", before, flush=True)
    neg_idx = mine_negatives(model, corpus, base_emb, pairs)
    keep = [i for i, n in enumerate(neg_idx) if n is not None]
    pairs = [pairs[i] for i in keep]
    pos = [pos_of[p["chunk_id"]] for p in pairs]
    neg = [corpus["passage"][neg_idx[i]] for i in keep]

    per_epoch, best = [], {"recall@5": before["dev"]["recall@5"], "epoch": 0}

    def on_epoch(ep: int) -> None:
        s = summary(ranks(model, corpus, dev_q))
        per_epoch.append({"epoch": ep, **s})
        print(f"epoch {ep}: dev {s}", flush=True)
        if s["recall@5"] > best["recall@5"]:
            best.update({"recall@5": s["recall@5"], "epoch": ep})
            model.save(str(OUT))

    train(model, pairs, pos, neg, a.epochs, on_epoch)
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "base_model": BASE, "train_pairs": len(pairs), "hyperparameters": HP, "epochs_run": a.epochs,
           "selection": "best development-set recall@5 over epochs (0 = keep the base model)",
           "per_epoch_dev": per_epoch, "chosen_epoch": best["epoch"], "before": before}
    if best["epoch"]:
        tuned = SentenceTransformer(str(OUT), device="cuda")
        emb = encode(tuned, corpus["passage"])
        res["after"] = {"dev": summary(ranks(tuned, corpus, dev_q, emb)),
                        "heldout_new": summary(ranks(tuned, corpus, held_q, emb))}
        print("after:", res["after"])
    else:
        print("no epoch beat the base model on the development set; nothing saved")
    (ROOT / "eval" / "results" / f"{date.today()}_embedder.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
