# Model card: FinSight embedder (`models/bge-small-finsight`) — not adopted

## Summary
Full fine-tune of `BAAI/bge-small-en-v1.5` for dense retrieval over the annual reports and call transcripts.
**Not adopted:** it failed the adoption rule fixed before training. The index uses the base model. Kept for
reference only.

## Training
- **Data:** the original 1,000 synthetic question → passage pairs written by local `qwen3:4b` (the same generator as
  the reranker's data), with eval and development pages (±1) excluded (tested).
- **Loss:** in-batch negatives (MultipleNegativesRankingLoss) plus one mined hard negative per question.
- **Procedure:** 3 epochs, about 1.5 h on the 6 GB laptop GPU; best epoch chosen on the development set.

## Evaluation
| | Dense dev recall@5 | Full pipeline dev recall@5 (base reranker) | (tuned reranker) | Held-out `questions_new`, dense recall@5 | recall@1 |
|---|---|---|---|---|---|
| Base bge-small | 0.61 | 0.833 | 0.927 | 0.50 | 0.31 |
| Fine-tune | **0.81** | 0.840 (+0.007) | 0.940 (+0.013) | 0.50 | 0.25 |

- **Adoption rule:** at least +0.02 dev recall@5 through the full `hybrid+rerank` pipeline. It gained +0.007 and
  +0.013, so it was not adopted, and the index was re-embedded back with the base model (verified: dense dev 0.607).
- **Reading:** the large dense gain on the dev set did not carry to Deepak's held-out questions. It mostly learned
  the generator's question style.

## Limitations and warning
- Trained on pairs that include pages later cited by eval sets 3 and 4. **Never score sets 3 or 4 with it.**

## Licence and files
- Base model MIT; training questions from `qwen3:4b` (Apache-2.0).
- Weights: `models/bge-small-finsight/` (129 MB, gitignored). Results: `eval/results/2026-12-07_embedder.json`;
  ADR-010.
