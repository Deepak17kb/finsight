# Licences and data terms

First checked 2026-11-25; updated 2026-11-27 (Phase 2 models, LLM APIs, NSE terms) and
2026-11-29 (Groq, Gemini output terms, gpt-oss, FinBERT).
Re-check before publishing a demo or training on any output.

## Models and libraries

| Component | Licence / terms | Notes for FinSight |
|---|---|---|
| `BAAI/bge-small-en-v1.5` (embeddings) | MIT (Hugging Face model card) | OK for any use. |
| `BAAI/bge-reranker-base` (reranker) | MIT ([model card](https://huggingface.co/BAAI/bge-reranker-base)) | OK for any use. The model card notes a newer BAAI reranker exists. |
| `sentence-transformers` | Apache-2.0 | — |
| RAGAS 0.4.4 | Apache-2.0 (confirmed from the installed package) | Usage reporting is switched off in `eval/run_answers.py`. |
| PostgreSQL, pgvector | PostgreSQL Licence (permissive) | — |
| PyTorch | BSD-3-Clause | — |
| PyMuPDF | AGPL-3.0 (or commercial) | Fine for a personal/open project. A *closed-source hosted* product would need the commercial licence or open-sourcing; relevant before any deployment. |
| `qwen3:4b` (Ollama) | Apache-2.0 | OK for fine-tuning and commercial use. Its outputs (synthetic questions) are used as training data for the embedder fine-tune (Phase 3); Apache-2.0 puts no limit on that. Gemini/Groq outputs are deliberately NOT used for training. |
| `llama3.2:3b` (Ollama) | Llama 3.2 Community Licence | Attribution required; check the acceptable-use policy before fine-tuning. |

## Hosted LLM APIs (keys in `.env`, verified working 2026-11-27)

| API | Terms that matter | What FinSight does |
|---|---|---|
| Gemini (free tier) | [Terms](https://aistudio.google.com/docs/terms), effective 2026-03-23. Read in full. Unpaid use: Google uses the content "to provide, improve, and develop" its products, and "human reviewers may read, annotate, and process your API input and output". "You may not use the Services to develop models that compete with the Services". Users must be 18+. India is an [available region](https://aistudio.google.com/docs/available-regions). **API clients offered to users in the EEA, Switzerland or the UK may use only paid services.** No clause against benchmarking or use as an evaluator. | Send only public documents and questions; never `.env` contents or personal data. **Do not train any model on Gemini outputs.** Phase 6: a public demo on the free tier would breach the EEA/UK clause; use a local or other model there, or restrict it. |
| Groq (free tier) | [Services Agreement](https://console.groq.com/docs/legal/services-agreement) (2026-06-22). **Sections 1 to 7 were read verbatim; the rest only as a summary.** Groq may not train on inputs or outputs. Requests are not retained by default; logs for abuse or faults are kept up to 30 days ([your data](https://console.groq.com/docs/your-data)). Customers may not "develop or improve products ... that are similar or compete with the Cloud Services". The [AI policy](https://console.groq.com/docs/legal/ai-policy) (read in full) has no rule against evaluation; it bars automated decisions with a material detrimental effect on individuals in areas such as finance without human supervision. Limits seen: 30 requests/min, 1,000/day, 8,000 tokens/min (which plan they belong to is not confirmed). | Fine for generating and grading answers in this project. Do not train on outputs. FinSight answers questions about companies; it makes no automated decisions about people. Since 2026-12-08 it also structures guidance sentences from the call transcripts into `guidance_items` (Phase 4 credibility). That is inference output stored as data, with every number checked against the source sentence; it is never used as training data. |
| `openai/gpt-oss-20b` (served by Groq) | [Apache-2.0](https://huggingface.co/openai/gpt-oss-20b) | OK. |

These are a reading of the pages, not legal advice.

## Data sources

| Source | Terms | Status |
|---|---|---|
| Yahoo Finance via `yfinance` | yfinance library: Apache-2.0. Data: Yahoo terms, intended for personal use. | Personal use OK. Do **not** redistribute raw price files or ship them in a hosted demo. |
| Company IR websites (annual reports, transcripts) | Public documents, downloaded once by Deepak or by a script. | Personal research use. Do not redistribute the PDFs. |
| **NSE (nseindia.com, nsearchives)** | ⚠️ The [NSE Terms of Use](https://www.nseindia.com/nse-terms-of-use) **prohibit systematic or automated data collection** ("scraping, data mining, extraction, harvesting"); NSE Data's portal terms bar it without written consent. Bulk/licensed access is via NSE Data & Analytics. | **Found 2026-11-27.** Phase 1 loaders fetch NSE data by script. **2026-11-28: Deepak decided to continue regardless** (his project, personal research). Kept by default: cache-first, low request rate, raw NSE files never committed or shipped in a public demo, sources stated in the README. Revisit before any public or commercial deployment. |

## Phase 3 base models

| Model | Licence | Decision |
|---|---|---|
| `ProsusAI/finbert` | **CC BY-NC-SA 4.0: non-commercial use only**, and share-alike. Parts of its training data carry their own terms. | Do not build the sentiment model on it: the result would inherit the restriction. Use a permissively licensed base (check it first) with Deepak's own labels; FinBERT may only be a comparison baseline. |
| `microsoft/deberta-v3-small` (sentiment base) | MIT (confirmed from the Hugging Face model metadata, 2026-12-06) | Used for the sentiment classifier. Its training labels were written by Claude (Anthropic); stated in the README. |
| `models/bge-reranker-finsight` (LoRA fine-tune of `BAAI/bge-reranker-base`, 2026-12-07) | Derivative of an MIT model, trained on questions written by `qwen3:4b` (Apache-2.0) over the companies' public PDFs. PEFT is Apache-2.0. | **Adopted as the default reranker.** Kept out of git (`models/`) because it is a 1 GB binary. If it is ever published, keep the MIT notice and say it was trained on synthetic questions. |
| `models/bge-small-finsight` (fine-tune of `BAAI/bge-small-en-v1.5`, 2026-12-07) | Same as above (MIT base, qwen3-written questions). | Not adopted (failed the dev-set rule); kept locally for reference only. |
| `Qwen/Qwen3-4B` (text-to-SQL base, via the `unsloth/Qwen3-4B` copy) | Apache-2.0 (Hugging Face metadata of `Qwen/Qwen3-4B`, checked 2026-12-08; the Unsloth copy carries no licence tag of its own and redistributes the same weights) | Used for the QLoRA text-to-SQL fine-tune (`notebooks/text_to_sql_qlora.ipynb`). Training pairs are template-generated (no LLM output, no API output); each SQL was executed. Unsloth, TRL and PEFT are Apache-2.0. The fine-tune stays in `models/` (gitignored). |

## Web UI fonts (checked 2026-12-18)

| Font | Licence | Decision |
|---|---|---|
| Source Sans 3, Source Serif 4, Source Code Pro (Adobe) | SIL Open Font License 1.1, Reserved Font Name "Source" | Self-hosted in `web/fonts/` (public site included). Copied unmodified from the Streamlit 1.68.0 package already in `.venv`; nothing downloaded. The licence notice is embedded in each file; `web/fonts/LICENSE.md` records it. Because of the Reserved Font Name, the files must not be subset or modified without renaming. |

## Still to check

- Groq Services Agreement sections 8 onwards (only a summary was read).
- BSE's website terms, if BSE is considered as an alternative to NSE.

## Checked 2026-12-08: Loughran–McDonald word lists

The Notre Dame SRAF page that distributes the Loughran–McDonald master dictionary and sentiment word lists says
they are **free for academic research only; any commercial use needs a licence** from the authors. FinSight is a
portfolio project, but it may be shown to employers and deployed as a public demo, so the lists are **not
downloaded or used**. The Q&A evasiveness detector (`finsight/analysis/evasiveness.py`) uses a short phrase list
written for this project instead (decline phrases such as "we don't give forward-looking guidance" and deflection
phrases such as "too early to say"). Decision for Deepak: if he is content that the project counts as academic
use, the LM uncertainty and weak-modal lists could be added as an extra hedging signal.
