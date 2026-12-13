# Model cards

One card per model FinSight trained. Every figure in them is measured and comes from `eval/results/`; the README's
"Phase 3 results" section has the full tables. The trained weights are in `models/` (gitignored, not published).

| Model | Card | Status | Headline result |
|---|---|---|---|
| Reranker (LoRA on bge-reranker-base) | [reranker.md](reranker.md) | **In use** (v3, default) | Held-out recall@5 0.75 → 0.94 (v1/v2 measured on `questions_new`, n = 16) |
| Embedder (bge-small fine-tune) | [embedder.md](embedder.md) | Not adopted | Dev dense recall@5 0.61 → 0.81, but no gain through the pipeline or on held-out questions |
| Text-to-SQL (Qwen3-4B QLoRA) | [text_to_sql.md](text_to_sql.md) | **In use** as the first fallback after Gemini | Dev lenient 0.30 → 0.82 (Gemini 0.88); valid SQL 0.40 → 0.97 |
| Sentiment (DeBERTa-v3-small) | [sentiment.md](sentiment.md) | **In use** (earnings-call diff) | Nested-CV macro F1 0.75 vs TF-IDF 0.55 (labels written by an AI) |
| Revenue-growth forecast (LightGBM + MAPIE CQR) | [revenue_forecast.md](revenue_forecast.md) | Research only (not shown to users) | Test MAE 5.53 pp vs naive 5.95 pp; 90% intervals 44 pp wide, 97% coverage |
| Anomaly detector (IsolationForest) | [anomaly_detector.md](anomaly_detector.md) | **In use** in the daily data update | Found 1 real data error in 19 flags (Paytm Q3 FY23 XBRL 10× too small) |

Rules every model follows (CLAUDE.md §3): time-based validation only; no training example from an eval page
(tested); fine-tuning teaches skills and formats, never company facts; results reported as measured, including
the ones that did not help.
