# Model card: FinSight sentiment classifier (`models/sentiment`, v4)

## Summary
Labels one sentence from an annual report or from management's remarks on an earnings call as positive, negative
or neutral. Fine-tune of `microsoft/deberta-v3-small`. **In use:** the earnings-call diff reports management's tone
with it (`finsight/models/sentiment.py`, Model Agent tool `call_diff`).

## Intended use
- Comparing the share of positive and negative management sentences between calls or reports of the 5 companies
  with documents.
- **Not for:** trading signals, analysts' questions, news, or any single sentence where the label matters on its
  own.

## Training data — read this first
- **The labels were written by Claude (an AI), not by a human annotator.** Deepak waived the human-label rule for
  these labels only (2026-12-06). All scores below measure agreement with Claude's labels.
- 297 scored sentences (30 per company × document type, seeded, management turns only for transcripts) plus 149
  extra, negative-rich training sentences: 446 in all. No sentence comes from a page any eval set cites (tested;
  4 were removed when eval set 3 arrived).
- Original 300: 101 positive, 28 negative, 171 neutral. Extra 150: 29 negative, 22 positive, 99 neutral.

## Evaluation (5-fold CV grouped by source document; lr and epochs chosen by inner CV)
| Model | Accuracy | Macro F1 | F1 negative | F1 positive |
|---|---|---|---|---|
| Majority class | 0.57 | 0.24 | 0.00 | 0.00 |
| TF-IDF + logistic regression (v4 data) | 0.67 | 0.55 | 0.28 | 0.62 |
| DeBERTa-v3-small, nested CV, original 300 only (v2) | 0.77 | 0.67 | 0.42 | 0.78 |
| **DeBERTa-v3-small, nested CV, v4 data (saved model's recipe)** | 0.79 | **0.75** | **0.63** | 0.78 |

- The extra negative-rich sentences are used in training folds only, never scored, so v2 and v4 are comparable
  (v4's scored set lost 3 sentences).
- The saved model is trained on all 446 sentences with lr 2e-5 and 8 epochs, chosen by 5-fold CV. That CV score
  (0.75) is optimistic because it also chose the settings.
- Tuning alone did not help (v1 fixed settings 0.672 vs v2 nested 0.667); more negative examples did.

## Limitations
- AI-written labels; agreement with experts is unmeasured.
- Few negatives (57 before the rule-5 removals); negative F1 0.63 is the weakest class.
- English corporate text of 5 Indian companies only.

## Licence and files
- Base model MIT (`docs/licences.md`). FinBERT was rejected: its licence is non-commercial.
- Weights: `models/sentiment/` (550 MB, gitignored). Labels: `data/labels/sentiment_todo.csv`,
  `sentiment_extra_todo.csv`. Train: `scripts/train_sentiment.py`.
- Results: `eval/results/2026-12-09_sentiment_nested_extra.json` (v4); earlier versions in the README.
