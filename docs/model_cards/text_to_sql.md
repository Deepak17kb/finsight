# Model card: finsight-sql (Qwen3-4B QLoRA, `models/finsight-sql`)

## Summary
Turns a question about figures, prices or governance into one read-only SQL query over FinSight's `quant` views.
QLoRA fine-tune of `Qwen/Qwen3-4B`, exported to a 2.5 GB q4_k_m GGUF and served by Ollama on the laptop GPU.
**In use as the first fallback:** the Quant Agent routes Gemini → finsight-sql → Groq (`finsight/agents/quant.py`).

## Intended use
- Generating SQL over the `quant` schema (companies, headline financials in ₹ crore, prices, shareholding, audit
  reports, governance events) for the 26 companies.
- Generated SQL always runs behind four safety layers (`finsight/quant/sql.py`): a static one-SELECT check, a READ
  ONLY transaction that is rolled back, a NOLOGIN role that can read only `quant`, and a 5 s timeout. Tests confirm
  the role cannot read raw tables even if the static check is bypassed.
- **Not for:** writing or changing data, other schemas, or answering from its own knowledge (it holds no company
  facts; rule 6).

## Training
- **Data:** 975 training pairs over 29 question families (`scripts/make_sql_pairs.py`). Each SQL comes from a
  hand-written template with parameters sampled from the database; no LLM wrote the questions or the SQL. Every SQL
  was executed and returned rows before it was kept.
- **Exclusions (tested, `tests/test_sql_pairs.py`):** no pair touches a company and fiscal year any eval question
  asks about, and none is a near-duplicate of an eval question.
- **Procedure:** Unsloth QLoRA on a free Colab T4 (`notebooks/text_to_sql_qlora.ipynb`), 2 epochs, 46 minutes;
  validation loss 0.0179 after epoch 1, 0.0127 after epoch 2. Non-thinking chat template matching training
  (`notebooks/Modelfile.finsight-sql`).

## Evaluation (dev, 146 questions, phrasing never used in training; scored by execution)
| Model | Strict | Lenient | Valid SQL | Median seconds |
|---|---|---|---|---|
| Gemini (`gemini-flash-lite-latest`) | 0.47 | **0.88** | 0.99 | 7.7 |
| **finsight-sql** | **0.76** | 0.82 | 0.97 | **3.6** |
| Base Qwen3-4B (thinking off) | 0.11 | 0.30 | 0.40 | 23 |

- Strict: result equals the gold SQL's result. Lenient: result contains the gold answer columns (column lists fixed
  before any fine-tune was scored). The comparison metric, lenient, was fixed before training.
- Paired lenient difference vs Gemini −0.055 (95% bootstrap CI −0.123 to +0.014): not significant, but it points
  to Gemini, so Gemini stays first.
- Held-out database questions written by Deepak (4, scored once after the routing decision): finsight-sql 3/4,
  Gemini 2/4. The miss (N015) is unanswerable from this database by design.

## Limitations
Systematic failures on phrasings training never used:
- "employee costs/revenue" returns employee cost alone (1/6);
- invents a `debt_to_equity` metric instead of dividing (0/4);
- "peak quarter" sorts by date, not value (0/3);
- "year to 1 March 2021" drops the window start (0/4);
- maps calendar quarters to the wrong fiscal quarter (1/8).

More varied training phrasings for these families (another Colab run) is the known fix.

## Licence and files
- Base model Apache-2.0 (`Qwen/Qwen3-4B`, via the `unsloth/Qwen3-4B` copy; `docs/licences.md`).
- Files: `models/finsight-sql/` (GGUF + LoRA zip, gitignored); Ollama model `finsight-sql`.
- Results: `eval/results/2026-12-11_sql_dev_ollama-finsight-sql.json`, `2026-12-11_sql_eval_ollama-finsight-sql.json`,
  baselines `2026-12-08_sql_dev_gemini.json`, `2026-12-09_sql_dev_ollama-qwen3-4b.json`.
