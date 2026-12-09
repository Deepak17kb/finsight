"""Phase 3: sentiment classifier (positive / negative / neutral) on management and annual-report sentences.

Base model: microsoft/deberta-v3-small (MIT). Labels: data/labels/sentiment_todo.csv. These were written by
Claude, not by a person (Deepak waived rule 1 on 2026-12-06), so scores measure agreement with Claude's labels.
Evaluation: nested cross-validation grouped by source document (no document in both train and test);
learning rate and epochs are chosen by inner folds only.
Baselines: majority class, TF-IDF + logistic regression (its C also chosen by inner folds).
The final model is trained on all of them and saved to models/sentiment/.
2026-12-09: sentences on eval-set pages were removed (rule 5; 300 -> 297 and 150 -> 149), see README.

--extra adds data/labels/sentiment_extra_todo.csv (149 negative-focused sentences, also labelled by Claude) to TRAINING
only. Test folds are always the original set (now 297), so scores stay comparable with earlier runs; an extra sentence joins a
training fold only when its source document is not in that fold's test part (outer and inner folds alike).

Usage: .venv\\Scripts\\python.exe scripts\\train_sentiment.py [--no-final | --final-only] [--extra]
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import torch
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import GroupKFold
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

ROOT = Path(__file__).resolve().parent.parent
BASE = "microsoft/deberta-v3-small"
LABELS = ["negative", "neutral", "positive"]
HP = dict(batch=16, max_len=128, weight_decay=0.01, warmup=0.1, seed=0)     # fixed recipe
LRS = [2e-5, 3e-5, 5e-5]          # chosen by inner cross-validation (nested), never on the outer test folds
EPOCHS = [4, 8, 12]
TFIDF_C = [0.3, 1.0, 3.0, 10.0]
_TOK = None


def tok():
    global _TOK
    _TOK = _TOK or AutoTokenizer.from_pretrained(BASE)
    return _TOK


def load(name: str = "sentiment_todo.csv") -> tuple[list[str], np.ndarray, np.ndarray]:
    rows = list(csv.DictReader(open(ROOT / "data" / "labels" / name, encoding="utf-8")))
    rows = [r for r in rows if r["label"] in LABELS]
    return ([r["sentence"] for r in rows], np.array([LABELS.index(r["label"]) for r in rows]),
            np.array([r["source_file"] for r in rows]))


def fit(texts: list[str], y: np.ndarray, lr: float, epochs: int, eval_texts: list[str] | None = None,
        eval_at: tuple[int, ...] = (), dev: str = "cuda"):
    """Fine-tune; returns (model, {epoch: predictions on eval_texts}) for each epoch in eval_at."""
    torch.manual_seed(HP["seed"])
    model = AutoModelForSequenceClassification.from_pretrained(BASE, num_labels=3, dtype=torch.float32).to(dev)
    counts = np.bincount(y, minlength=3)
    weight = torch.tensor(len(y) / (3 * np.maximum(counts, 1)), dtype=torch.float, device=dev)   # class balance
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=HP["weight_decay"])
    steps = epochs * -(-len(y) // HP["batch"])
    sched = get_linear_schedule_with_warmup(opt, int(HP["warmup"] * steps), steps)
    rng = np.random.default_rng(HP["seed"])
    snaps = {}
    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(y))
        for i in range(0, len(y), HP["batch"]):
            b = order[i:i + HP["batch"]]
            enc = tok()([texts[j] for j in b], truncation=True, max_length=HP["max_len"], padding=True,
                        return_tensors="pt").to(dev)
            loss = torch.nn.functional.cross_entropy(model(**enc).logits, torch.tensor(y[b], device=dev), weight=weight)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
        if ep in eval_at and eval_texts is not None:
            snaps[ep] = predict(model, eval_texts)
    model.eval()
    return model, snaps


@torch.no_grad()
def predict(model, texts: list[str], dev: str = "cuda") -> np.ndarray:
    model.eval()
    out = []
    for i in range(0, len(texts), 64):
        enc = tok()(texts[i:i + 64], truncation=True, max_length=HP["max_len"], padding=True, return_tensors="pt").to(dev)
        out.append(model(**enc).logits.argmax(-1).cpu().numpy())
    return np.concatenate(out)


def scores(y, p) -> dict:
    return {"accuracy": float(accuracy_score(y, p)), "macro_f1": float(f1_score(y, p, average="macro")),
            "f1_per_class": dict(zip(LABELS, map(float, f1_score(y, p, average=None, labels=[0, 1, 2]))))}


Extra = tuple[list[str], np.ndarray, np.ndarray]        # (texts, labels, source documents), training-only sentences
NO_EXTRA: Extra = ([], np.array([], dtype=int), np.array([], dtype=str))


def drop_docs(extra: Extra, docs: np.ndarray) -> Extra:
    keep = np.array([g not in set(docs) for g in extra[2]], dtype=bool)
    return [t for t, k in zip(extra[0], keep) if k], extra[1][keep], extra[2][keep]


def train_part(texts: list[str], y: np.ndarray, idx: np.ndarray, extra: Extra,
               held_out: np.ndarray) -> tuple[list[str], np.ndarray]:
    """Rows idx plus every extra sentence whose document is not among the held-out documents."""
    ex = drop_docs(extra, held_out)
    return [texts[i] for i in idx] + ex[0], np.concatenate([y[idx], ex[1]]).astype(int)


def select_deberta(texts: list[str], y: np.ndarray, groups: np.ndarray, n_splits: int,
                   extra: Extra = NO_EXTRA) -> tuple[tuple[float, int], dict]:
    """Pick (lr, epochs) by pooled macro-F1 over a GroupKFold of the given data only (extras train, never score)."""
    pooled = {(lr, ep): np.zeros_like(y) for lr in LRS for ep in EPOCHS}
    for tr, va in GroupKFold(n_splits=n_splits).split(texts, y, groups):
        trt, ytr = train_part(texts, y, tr, extra, groups[va])
        for lr in LRS:
            model, snaps = fit(trt, ytr, lr, max(EPOCHS), [texts[i] for i in va], tuple(EPOCHS))
            for ep, p in snaps.items():
                pooled[(lr, ep)][va] = p
            del model
            torch.cuda.empty_cache()
    table = {f"lr={k[0]:g},epochs={k[1]}": float(f1_score(y, p, average="macro")) for k, p in pooled.items()}
    best = max(pooled, key=lambda k: f1_score(y, pooled[k], average="macro"))
    return best, table


def select_tfidf(texts: list[str], y: np.ndarray, groups: np.ndarray, n_splits: int = 3,
                 extra: Extra = NO_EXTRA) -> float:
    best, best_f1 = 1.0, -1.0
    for c in TFIDF_C:
        p = np.zeros_like(y)
        for tr, va in GroupKFold(n_splits=n_splits).split(texts, y, groups):
            vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            trt, ytr = train_part(texts, y, tr, extra, groups[va])
            m = LogisticRegression(C=c, max_iter=2000, class_weight="balanced").fit(vec.fit_transform(trt), ytr)
            p[va] = m.predict(vec.transform([texts[i] for i in va]))
        f = f1_score(y, p, average="macro")
        if f > best_f1:
            best, best_f1 = c, f
    return best


def train_final(texts: list[str], y: np.ndarray, groups: np.ndarray, extra: Extra) -> dict:
    """Pick lr/epochs by 5-fold grouped CV on all labelled sentences, then train on everything and save."""
    (blr, bep), table = select_deberta(texts, y, groups, n_splits=5, extra=extra)
    model, _ = fit(texts + extra[0], np.concatenate([y, extra[1]]).astype(int), blr, bep)
    out = ROOT / "models" / "sentiment"
    model.config.id2label = dict(enumerate(LABELS))
    model.config.label2id = {l: i for i, l in enumerate(LABELS)}
    model.save_pretrained(out)
    tok().save_pretrained(out)
    print("saved", out, blr, bep)
    return {"lr": blr, "epochs": bep, "selection_macro_f1": table, "extra_used": len(extra[0]),
            "trained_on": len(texts) + len(extra[0])}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-final", action="store_true")
    ap.add_argument("--final-only", action="store_true", help="skip the cross-validation; only train the saved model")
    ap.add_argument("--extra", action="store_true", help="train with sentiment_extra_todo.csv as well")
    a = ap.parse_args()
    texts, y, groups = load()
    extra = load("sentiment_extra_todo.csv") if a.extra else NO_EXTRA
    assert not set(extra[0]) & set(texts), "extra sentences must not repeat the scored set"
    if a.final_only:
        res = {"date": str(date.today()), "final_model": train_final(texts, y, groups, extra)}
        (ROOT / "eval" / "results" / f"{date.today()}_sentiment_final{'_extra' if a.extra else ''}.json").write_text(
            json.dumps(res, indent=2), encoding="utf-8")
        return 0
    preds = {k: np.zeros_like(y) for k in ("majority", "tfidf_logreg", "deberta_v3_small")}
    chosen = []
    for k, (tr, te) in enumerate(GroupKFold(n_splits=5).split(texts, y, groups)):
        tet = [texts[i] for i in te]
        ex = drop_docs(extra, groups[te])                    # extras from outer-test documents are never used
        trt, ytr = train_part(texts, y, tr, ex, groups[te])
        preds["majority"][te] = np.bincount(y[tr]).argmax()
        c = select_tfidf([texts[i] for i in tr], y[tr], groups[tr], extra=ex)
        vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
        lr = LogisticRegression(C=c, max_iter=2000, class_weight="balanced").fit(vec.fit_transform(trt), ytr)
        preds["tfidf_logreg"][te] = lr.predict(vec.transform(tet))
        (blr, bep), _ = select_deberta([texts[i] for i in tr], y[tr], groups[tr], n_splits=3, extra=ex)   # inner CV, outer-train only
        model, _ = fit(trt, ytr, blr, bep)
        preds["deberta_v3_small"][te] = predict(model, tet)
        chosen.append({"fold": k + 1, "tfidf_C": c, "lr": blr, "epochs": bep, "extra_used": len(ex[0])})
        del model
        torch.cuda.empty_cache()
        print(f"fold {k + 1}/5 done: {chosen[-1]}", flush=True)
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "labels": f"{len(texts)} sentences labelled by Claude (AI), not a person; scores = agreement with those labels",
           "extra_training": (f"{len(extra[0])} negative-focused sentences (sentiment_extra_todo.csv, also Claude-labelled), "
                              "training folds only, never scored" if a.extra else None),
           "extra_class_counts": dict(zip(LABELS, map(int, np.bincount(extra[1], minlength=3)))) if a.extra else None,
           "class_counts": dict(zip(LABELS, map(int, np.bincount(y, minlength=3)))),
           "cv": "nested: outer 5-fold GroupKFold by source document; settings chosen by inner 3-fold GroupKFold",
           "base_model": BASE, "recipe": HP, "grid": {"lr": LRS, "epochs": EPOCHS, "tfidf_C": TFIDF_C},
           "chosen_per_outer_fold": chosen,
           "results": {k: scores(y, p) for k, p in preds.items()}}
    print(json.dumps(res["results"], indent=2))
    if not a.no_final:
        res["final_model"] = train_final(texts, y, groups, extra)
    (ROOT / "eval" / "results" / f"{date.today()}_sentiment_nested{'_extra' if a.extra else ''}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
