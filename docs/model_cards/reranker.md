# Model card: FinSight reranker (`models/bge-reranker-finsight`, v3)

## Summary
A cross-encoder that re-orders the passages hybrid search (dense + full-text, fused by RRF) returns, so the passage
that answers a question comes first. LoRA (r = 16) fine-tune of `BAAI/bge-reranker-base`, merged into the weights.
**In use:** the default reranker whenever the folder exists; `FINSIGHT_RERANK_MODEL` overrides it.

## Intended use
- Reranking annual-report and earnings-call passages for the 5 companies with documents (TCS, Infosys, HCLTech,
  Persistent, Paytm), inside FinSight's `hybrid+rerank` pipeline.
- **Not for:** other companies' documents, other languages, or deciding on its own whether to answer. Its score is
  logged, not used to abstain (ADR-011): natural questions score low even on relevant passages.

## Training
- **Data:** 981 synthetic question → passage pairs (`data/labels/embed_pairs.jsonl`) written by local `qwen3:4b`,
  one question per passage (transcript text, annual-report text, tables). Each question is trained against 3 hard
  negatives mined from hybrid search.
- **Exclusions (rule 5, tested):** every page an eval set cites, the pages either side, and every development page.
  Hard negatives also skip eval and development pages.
- **Hand check of the pairs (20 random):** 13 good, 2 weak, 5 with a wrong premise; all 20 point to the right
  passage (`eval/results/2026-12-07_embed_pairs_handcheck.md`).
- **Procedure:** 6 GB laptop GPU; best epoch chosen on the development set (150 machine-written questions, no
  overlap with eval pages). Adoption rule fixed before training: dev recall@5 through the full pipeline must rise by
  at least 0.02 over the base reranker.

## Evaluation
| | recall@5 (dev, full pipeline) | Held-out `questions_new` recall@5 | recall@1 |
|---|---|---|---|
| Base `bge-reranker-base` | 0.833 | 0.75 | 0.50 |
| v1 (2026-12-07, retired) | 0.927 | 0.94 | 0.63 |
| v2 (2026-12-09, retired) | 0.933 | 0.94 | 0.50 |
| **v3 (2026-12-12, in use)** | 0.927 | 0.833* | 0.50* |

\* v3's held-out figures come from the training script's own reranking metric (hybrid top-50), where v2 also scores
0.833 / 0.44, so they are not on the same scale as the pipeline figures above it.

- Held-out set: 16 page-cited questions written by Deepak; 95% CI for recall@5 0.94 is 0.72–0.99. Small sample.
- The gain is mostly on calculation questions: three moved from ranks 9, 6, 7 to 1, 2, 2 (v1).
- **Side effect:** a usable low-confidence signal. Wrong-company development questions scoring ≥ 0.9 fell from
  84/150 (base) to 5/150; the 0.30 threshold flags 5/150 right-company and 135/150 wrong-company questions (v3).
- Why v2 and v3 exist: eval sets 3 and 4 cited pages the earlier versions had trained on, so they were retrained
  without them (rule 5), regardless of score.

## Limitations
- The training questions are machine-written; the dev set comes from the same generator, so dev gains overstate
  real gains.
- Cannot fix first-stage misses: if the right page is not among the hybrid candidates, reranking does not help.
- English financial text of 5 Indian companies only.

## Licence and files
- Base model MIT; training questions from `qwen3:4b` (Apache-2.0) over the companies' public reports
  (`docs/licences.md`).
- Weights: `models/bge-reranker-finsight/` (1.1 GB, gitignored). v1 and v2 backups: `F:\FinSight\models\`.
- Reproduce: `scripts/make_embed_train.py`, then `scripts/train_reranker.py`; results
  `eval/results/2026-12-07_reranker.json`, `2026-12-09_reranker.json`, `2026-12-12_reranker.json`; ADR-010.
