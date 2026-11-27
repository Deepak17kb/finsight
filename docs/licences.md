# Licences and data terms

First checked 2026-11-25; updated 2026-11-27 (Phase 2 models, LLM APIs, NSE terms).
Re-check before publishing a demo or training on any output.

## Models and libraries

| Component | Licence / terms | Notes for FinSight |
|---|---|---|
| `BAAI/bge-small-en-v1.5` (embeddings) | MIT (Hugging Face model card) | OK for any use. |
| `BAAI/bge-reranker-base` (reranker) | MIT ([model card](https://huggingface.co/BAAI/bge-reranker-base)) | OK for any use. The model card notes a newer BAAI reranker exists. |
| `sentence-transformers` | Apache-2.0 | — |
| RAGAS | Apache-2.0 | To confirm when installed. |
| PostgreSQL, pgvector | PostgreSQL Licence (permissive) | — |
| PyTorch | BSD-3-Clause | — |
| PyMuPDF | AGPL-3.0 (or commercial) | Fine for a personal/open project. A *closed-source hosted* product would need the commercial licence or open-sourcing; relevant before any deployment. |
| `qwen3:4b` (Ollama) | Apache-2.0 | OK for fine-tuning and commercial use. |
| `llama3.2:3b` (Ollama) | Llama 3.2 Community Licence | Attribution required; check the acceptable-use policy before fine-tuning. |

## Hosted LLM APIs (keys in `.env`, verified working 2026-11-27)

| API | Terms that matter | What FinSight does |
|---|---|---|
| Gemini (free tier) | Per the [Gemini API Additional Terms](https://ai.google.dev/terms), on **unpaid** services Google uses submitted prompts and responses to improve its products, and human reviewers may read them. | Only send public documents (annual reports, transcripts) and questions. Never send `.env` contents or private data. **Do not use Gemini outputs as training data** until the output-use terms are re-read (rule 11). |
| Groq (free tier) | **Not yet checked**: the search returned nothing on Groq's terms. | TODO before using Groq outputs for anything beyond eval grading: read console.groq.com terms. |

## Data sources

| Source | Terms | Status |
|---|---|---|
| Yahoo Finance via `yfinance` | yfinance library: Apache-2.0. Data: Yahoo terms, intended for personal use. | Personal use OK. Do **not** redistribute raw price files or ship them in a hosted demo. |
| Company IR websites (annual reports, transcripts) | Public documents, downloaded once by Deepak or by a script. | Personal research use. Do not redistribute the PDFs. |
| **NSE (nseindia.com, nsearchives)** | ⚠️ The [NSE Terms of Use](https://www.nseindia.com/nse-terms-of-use) **prohibit systematic or automated data collection** ("scraping, data mining, extraction, harvesting"); NSE Data's portal terms bar it without written consent. Bulk/licensed access is via NSE Data & Analytics. | **Problem found 2026-11-27.** Phase 1 loaders (`fetch_xbrl.py`, `fetch_governance.py`, `fetch_documents.py`, the announcements lookups) fetched NSE data by script. The data is cached locally. **No further automated NSE fetching until Deepak decides** (see CLAUDE.md Current status). Never redistribute NSE-derived raw files or publish them in a demo. |

## Still to check

- Groq terms (outputs, data retention).
- Gemini output-use terms before any output is used as training data (Phase 3).
- Base-model licence for the text-to-SQL fine-tune (Phase 3).
- FinBERT licence (Phase 3).
- BSE's website terms, if BSE is considered as an alternative to NSE.
