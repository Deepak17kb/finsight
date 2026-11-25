# Licences and data terms

Checked 2026-11-25. Re-check before publishing a demo or training on any output.

| Component | Licence / terms | Notes for FinSight |
|---|---|---|
| Yahoo Finance data via `yfinance` | yfinance library: Apache-2.0. Data: Yahoo terms, intended for personal use. | Fine for a personal portfolio project. Do **not** redistribute raw price files (cache is gitignored) or ship them in the hosted demo; the demo should fetch on demand. |
| PostgreSQL | PostgreSQL Licence (permissive) | — |
| pgvector | PostgreSQL Licence | — |
| `qwen3:4b` (Ollama) | Apache-2.0 | OK for fine-tuning and commercial use. |
| `llama3.2:3b` (Ollama) | Llama 3.2 Community Licence | Attribution required; check the acceptable-use policy before fine-tuning. |
| PyTorch | BSD-3-Clause | — |

TODO (later phases): Gemini / Groq API terms before using any API output as
training data (CLAUDE.md rule 11); base-model licence for the text-to-SQL
fine-tune; FinBERT / bge model licences.
