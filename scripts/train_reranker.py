"""Phase 3: fine-tune the bge-reranker-base cross-encoder with LoRA (PEFT) and hard negatives.

Training data: data/labels/embed_pairs.jsonl (synthetic questions; eval and dev pages excluded, tested).
For each question the current `hybrid` search (dense + BM25) of its company gives candidates; 3 that are
NOT on the gold page (nor on any eval or dev page) become hard negatives, the source passage is the positive. Loss: softmax cross-entropy
over the group (positive first), i.e. the reranker learns to put the right passage above near-misses.
LoRA (r=16) keeps memory low enough for the 6 GB laptop GPU; the adapter is merged before saving.

Selection: nDCG@10 on the development set after each epoch (epoch 0 = base model).
Report: reranking the hybrid top-50, base vs tuned, on the dev set (used for selection) and on
eval/questions_new.csv (held out, scored once at the end).

Usage: .venv\\Scripts\\python.exe scripts\\train_reranker.py [--epochs 2]
Writes models/bge-reranker-finsight/ and eval/results/<date>_reranker.json.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from finsight.db import get_engine  # noqa: E402
from finsight.rag.embed import passage_text  # noqa: E402
from finsight.rag.pipeline import CONFIGS, run  # noqa: E402
from finsight.rag.rerank import BASE_RERANK_MODEL  # noqa: E402
from make_embed_train import excluded_pages  # noqa: E402
from train_embedder import dev_questions, heldout_questions  # noqa: E402

OUT = ROOT / "models" / "bge-reranker-finsight"
HP = dict(lr=1e-4, lora_r=16, lora_alpha=32, lora_dropout=0.1, negatives=3, neg_pool=20, queries_per_step=4,
          max_len=512, warmup=0.1, seed=0, candidates=50)


def candidates(conn, q: dict, k: int) -> list:
    return run(conn, q["question"], [q["symbol"]], CONFIGS["hybrid"], k=k).hits


def is_gold(h, q: dict) -> bool:
    return h.path == "data/pdfs/" + q["source_file"] and h.page == q["page"]


def usable_negatives(hits: list, q: dict, banned: set[tuple[str, int]]) -> list:
    """Hard negatives for one training question: not the gold page, and never an eval or dev page (+-1 for eval),
    because a passage shown in training, even as a negative, is training data (rule 5)."""
    return [h for h in hits if not is_gold(h, q)
            and (h.path.replace("\\", "/").split("data/pdfs/", 1)[-1], h.page) not in banned]


@torch.no_grad()
def score(model, tok, query: str, passages: list[str]) -> np.ndarray:
    model.eval()
    out = []
    for i in range(0, len(passages), 32):
        enc = tok([query] * len(passages[i:i + 32]), passages[i:i + 32], truncation="only_second",
                  max_length=HP["max_len"], padding=True, return_tensors="pt").to(model.device)
        with torch.autocast("cuda", dtype=torch.float16):
            out.append(model(**enc).logits.float().view(-1).cpu().numpy())
    return np.concatenate(out) if out else np.zeros(0)


def evaluate(model, tok, cands: list[tuple[dict, list]]) -> dict:
    """Rerank each question's hybrid candidates; metrics on the first chunk from the gold page."""
    rk, ndcg = [], []
    for q, hits in cands:
        s = score(model, tok, q["question"], [passage_text(h.context, h.text) for h in hits])
        order = [hits[i] for i in np.argsort(-s, kind="stable")]
        rel = [1 if is_gold(h, q) else 0 for h in order]
        rk.append(rel.index(1) + 1 if 1 in rel else None)
        dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rel[:10]))
        ideal = sum(1 / math.log2(i + 2) for i in range(min(10, sum(rel))))
        ndcg.append(dcg / ideal if ideal else 0.0)
    n = len(rk)
    at = lambda k: round(sum(1 for r in rk if r and r <= k) / n, 3)   # noqa: E731
    return {"n": n, "recall@1": at(1), "recall@5": at(5), "recall@20": at(20),
            "mrr@20": round(sum(1 / r for r in rk if r and r <= 20) / n, 3), "ndcg@10": round(float(np.mean(ndcg)), 3),
            "gold_in_candidates": round(sum(1 for r in rk if r) / n, 3)}


def load_model():
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(BASE_RERANK_MODEL)
    base = AutoModelForSequenceClassification.from_pretrained(BASE_RERANK_MODEL, dtype=torch.float32).to("cuda")
    base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    cfg = LoraConfig(r=HP["lora_r"], lora_alpha=HP["lora_alpha"], lora_dropout=HP["lora_dropout"],
                     target_modules=["query", "key", "value", "dense"], modules_to_save=["classifier"],
                     task_type="SEQ_CLS")
    return get_peft_model(base, cfg), tok


def main() -> int:
    from transformers import get_linear_schedule_with_warmup

    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=2)
    a = ap.parse_args()
    rng = random.Random(HP["seed"])
    torch.manual_seed(HP["seed"])
    pairs = [json.loads(x) for x in (ROOT / "data" / "labels" / "embed_pairs.jsonl").read_text(encoding="utf-8").splitlines()]
    dev_q, held_q = dev_questions(), heldout_questions()
    banned = excluded_pages()
    groups = []
    with get_engine().connect() as conn:
        from sqlalchemy import text
        pos = {r.chunk_id: passage_text(r.context, r.text) for r in conn.execute(text(
            "SELECT chunk_id, context, text FROM rag_chunks WHERE chunk_id = ANY(:i)"), {"i": [p["chunk_id"] for p in pairs]})}
        for p in pairs:
            if p["chunk_id"] not in pos:
                continue
            negs = usable_negatives(candidates(conn, p, HP["neg_pool"]), p, banned)
            if len(negs) >= HP["negatives"]:
                groups.append((p["question"], [pos[p["chunk_id"]]] +
                               [passage_text(h.context, h.text) for h in rng.sample(negs, HP["negatives"])]))
        dev_c = [(q, candidates(conn, q, HP["candidates"])) for q in dev_q]
        held_c = [(q, candidates(conn, q, HP["candidates"])) for q in held_q]
    print(f"{len(groups)} training groups; dev {len(dev_c)}, held-out {len(held_c)}", flush=True)

    model, tok = load_model()
    base_dev = evaluate(model.get_base_model(), tok, dev_c)   # LoRA starts at zero, so this equals the base model
    before = {"dev": base_dev, "heldout_new": evaluate(model.get_base_model(), tok, held_c)}
    print("base:", before, flush=True)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=HP["lr"])
    steps = a.epochs * -(-len(groups) // HP["queries_per_step"])
    sched = get_linear_schedule_with_warmup(opt, int(HP["warmup"] * steps), steps)
    scaler = torch.amp.GradScaler()
    best, per_epoch = {"ndcg@10": base_dev["ndcg@10"], "epoch": 0}, []
    g = len(groups[0][1])
    for ep in range(1, a.epochs + 1):
        model.train()
        order = list(range(len(groups)))
        rng.shuffle(order)
        for i in range(0, len(order), HP["queries_per_step"]):
            batch = [groups[j] for j in order[i:i + HP["queries_per_step"]]]
            qs = [q for q, ps in batch for _ in ps]
            ps = [p for _, pp in batch for p in pp]
            enc = tok(qs, ps, truncation="only_second", max_length=HP["max_len"], padding=True, return_tensors="pt").to("cuda")
            with torch.autocast("cuda", dtype=torch.float16):
                logits = model(**enc).logits.float().view(len(batch), g)
            loss = torch.nn.functional.cross_entropy(logits, torch.zeros(len(batch), dtype=torch.long, device="cuda"))
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
        s = evaluate(model, tok, dev_c)
        per_epoch.append({"epoch": ep, **s})
        print(f"epoch {ep}: dev {s}", flush=True)
        if s["ndcg@10"] > best["ndcg@10"]:
            best.update({"ndcg@10": s["ndcg@10"], "epoch": ep})
            model.save_pretrained(str(OUT / "adapter"))
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "base_model": BASE_RERANK_MODEL, "train_groups": len(groups), "hyperparameters": HP, "epochs_run": a.epochs,
           "selection": "best development-set nDCG@10 over epochs (0 = keep the base model)",
           "per_epoch_dev": per_epoch, "chosen_epoch": best["epoch"], "before": before}
    if best["epoch"]:
        from peft import PeftModel
        from transformers import AutoModelForSequenceClassification

        del model
        torch.cuda.empty_cache()
        base = AutoModelForSequenceClassification.from_pretrained(BASE_RERANK_MODEL, dtype=torch.float32)
        merged = PeftModel.from_pretrained(base, str(OUT / "adapter")).merge_and_unload().to("cuda")
        merged.save_pretrained(str(OUT))
        tok.save_pretrained(str(OUT))
        res["after"] = {"dev": evaluate(merged, tok, dev_c), "heldout_new": evaluate(merged, tok, held_c)}
        print("after:", res["after"])
    else:
        print("no epoch beat the base model on the development set; nothing saved")
    (ROOT / "eval" / "results" / f"{date.today()}_reranker.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
