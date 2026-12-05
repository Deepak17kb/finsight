"""Phase 3: sentiment classifier (positive / negative / neutral) on management and annual-report sentences.

Base model: microsoft/deberta-v3-small (MIT). Labels: data/labels/sentiment_todo.csv. These were written by
Claude, not by a person (Deepak waived rule 1 on 2026-12-06), so scores measure agreement with Claude's labels.
Evaluation: 5-fold cross-validation grouped by source document (no document in both train and test).
Baselines: majority class, TF-IDF + logistic regression. Settings fixed before the first run.
The final model is trained on all 300 and saved to models/sentiment/.

Usage: .venv\\Scripts\\python.exe scripts\\train_sentiment.py [--no-final]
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
from transformers import AutoModelForSequenceClassification, AutoTokenizer

ROOT = Path(__file__).resolve().parent.parent
BASE = "microsoft/deberta-v3-small"
LABELS = ["negative", "neutral", "positive"]
HP = dict(epochs=8, lr=3e-5, batch=16, max_len=128, weight_decay=0.01, seed=0)


def load() -> tuple[list[str], np.ndarray, list[str]]:
    rows = list(csv.DictReader(open(ROOT / "data" / "labels" / "sentiment_todo.csv", encoding="utf-8")))
    rows = [r for r in rows if r["label"] in LABELS]
    return [r["sentence"] for r in rows], np.array([LABELS.index(r["label"]) for r in rows]), [r["source_file"] for r in rows]


def fit(texts: list[str], y: np.ndarray, dev: str = "cuda"):
    torch.manual_seed(HP["seed"])
    tok = AutoTokenizer.from_pretrained(BASE)
    model = AutoModelForSequenceClassification.from_pretrained(BASE, num_labels=3, dtype=torch.float32).to(dev)
    counts = np.bincount(y, minlength=3)
    weight = torch.tensor(len(y) / (3 * np.maximum(counts, 1)), dtype=torch.float, device=dev)   # class balance
    opt = torch.optim.AdamW(model.parameters(), lr=HP["lr"], weight_decay=HP["weight_decay"])
    rng = np.random.default_rng(HP["seed"])
    model.train()
    for _ in range(HP["epochs"]):
        order = rng.permutation(len(y))
        for i in range(0, len(y), HP["batch"]):
            b = order[i:i + HP["batch"]]
            enc = tok([texts[j] for j in b], truncation=True, max_length=HP["max_len"], padding=True, return_tensors="pt").to(dev)
            loss = torch.nn.functional.cross_entropy(model(**enc).logits, torch.tensor(y[b], device=dev), weight=weight)
            opt.zero_grad()
            loss.backward()
            opt.step()
    model.eval()
    return tok, model


@torch.no_grad()
def predict(tok, model, texts: list[str], dev: str = "cuda") -> np.ndarray:
    out = []
    for i in range(0, len(texts), 64):
        enc = tok(texts[i:i + 64], truncation=True, max_length=HP["max_len"], padding=True, return_tensors="pt").to(dev)
        out.append(model(**enc).logits.argmax(-1).cpu().numpy())
    return np.concatenate(out)


def scores(y, p) -> dict:
    return {"accuracy": float(accuracy_score(y, p)), "macro_f1": float(f1_score(y, p, average="macro")),
            "f1_per_class": dict(zip(LABELS, map(float, f1_score(y, p, average=None, labels=[0, 1, 2]))))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-final", action="store_true")
    a = ap.parse_args()
    texts, y, groups = load()
    preds = {k: np.zeros_like(y) for k in ("majority", "tfidf_logreg", "deberta_v3_small")}
    for k, (tr, te) in enumerate(GroupKFold(n_splits=5).split(texts, y, groups)):
        trt, tet = [texts[i] for i in tr], [texts[i] for i in te]
        preds["majority"][te] = np.bincount(y[tr]).argmax()
        vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)
        lr = LogisticRegression(max_iter=2000, class_weight="balanced").fit(vec.fit_transform(trt), y[tr])
        preds["tfidf_logreg"][te] = lr.predict(vec.transform(tet))
        tok, model = fit(trt, y[tr])
        preds["deberta_v3_small"][te] = predict(tok, model, tet)
        del model
        torch.cuda.empty_cache()
        print(f"fold {k + 1}/5 done")
    res = {"date": str(date.today()),
           "commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip(),
           "labels": "300 sentences labelled by Claude (AI), not a person; scores = agreement with those labels",
           "class_counts": dict(zip(LABELS, map(int, np.bincount(y, minlength=3)))),
           "cv": "5-fold GroupKFold by source document", "base_model": BASE, "hyperparameters": HP,
           "results": {k: scores(y, p) for k, p in preds.items()}}
    print(json.dumps(res["results"], indent=2))
    (ROOT / "eval" / "results" / f"{date.today()}_sentiment.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    if not a.no_final:
        tok, model = fit(texts, y)
        out = ROOT / "models" / "sentiment"
        model.config.id2label = dict(enumerate(LABELS))
        model.config.label2id = {l: i for i, l in enumerate(LABELS)}
        model.save_pretrained(out)
        tok.save_pretrained(out)
        print("saved", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
