# Design decisions

## ADR-001 — Bitemporal fact model (2026-11-25)

**Context.** Predictive models and event studies must only see figures that
were public on the prediction date (CLAUDE.md hard rule 4). Indian companies
restate prior-period figures, and the same figure arrives from several
sources (XBRL, annual-report PDF, yfinance).

**Decision.** `financial_facts` stores one row per *version* of a figure, with
two time axes:

| Column | Axis | Meaning |
|---|---|---|
| `valid_from`, `valid_to` | valid time | Fiscal period the figure describes (FY2026 Q1 = 2025-04-01..2025-06-30). Derived from `fiscal_year`/`fiscal_quarter`, never typed by hand. |
| `known_at` | knowledge time (start) | Date the figure became public. |
| `superseded_at` | knowledge time (end) | Date a restatement replaced it. `NULL` = current version. |
| `recorded_at` | system time | When FinSight ingested it (audit only). |

"As known on date *d*" = `known_at <= d AND (superseded_at IS NULL OR superseded_at > d)`,
available as Python `finsight.facts.as_of(stmt, d)` and SQL `facts_as_of(d)`.

**Write rules** (`upsert_fact`), per key *(symbol, metric, period, consolidated, source)*:

| Incoming vs current version | Result |
|---|---|
| No current version | `inserted` |
| Same value, same or later `known_at` | `unchanged` (keeps the earliest `known_at`) |
| Same value, earlier `known_at`, no predecessor | `backdated` (`known_at` moved earlier) |
| Different value, later `known_at` | `restated`: old row gets `superseded_at`, new row inserted |
| Different value, same/earlier `known_at` | `conflict`: nothing written, row in `data_quality_flags` |

A partial unique index guarantees at most one current version per key.
Sources are separate versions on purpose; readers pick xbrl > pdf > yfinance
and the Phase 1 cross-checker flags disagreements.

**Guards.** `Fact` rejects `known_at <= period end` (a result cannot be public
before its period closes) and unknown metric names (`finsight/metrics.py`).

**Known limitation.** `known_at` is a DATE. Results are often announced
during or after market hours, so for "before the announcement" use
`as_of(d - 1 day)`. Revisit if intraday event studies are needed.

## ADR-002 — Project environment (2026-11-25)

- Python 3.11 venv at `.venv/` (via `uv`); system Python 3.14 is not used.
- PyTorch from the CUDA 12.8 wheel index, kept out of `pyproject.toml` so a
  plain install never swaps in the CPU build.
- Postgres 17 + pgvector 0.8 in Docker (`docker-compose.yml`).
- Tests use a throwaway `finsight_test` database; real data is never touched.

## ADR-003 — LTIMindtree ticker (2026-11-25)

`LTIM.NS` returns no data on Yahoo. `LTM.NS` ("LTM Limited", website ltm.com)
has history from 2016-07-21, the L&T Infotech listing date, so it was treated
as the same entity under a new name. Symbol stored as `LTM`. Confirmed when
Deepak approved the final list (2026-11-25).

## ADR-004 — XBRL ingestion from NSE (2026-11-26)

**Sources.** Two NSE JSON listings, both reachable from a script with plain
`requests` and a browser User-Agent:
- `api/corporates-financial-results?symbol=…&period=Quarterly|Annual`:
  legacy results filings (through about Q3 FY2025).
- `api/integrated-filing-results?symbol=…&type=Integrated Filing- Financials`:
  SEBI Integrated Filing (2025 onward).

Both link to raw XBRL instance XML using the same element names
(`in-bse-fin` and the newer `in-capmkt` taxonomy). Raw files are cached in
`data/xbrl/<SYMBOL>/`.

**Parser.** The Python stdlib `xml.etree` reads the instance directly.
Arelle (listed in the stack) was not needed: the instances are
self-contained, and we read about 20 headline elements without taxonomy
validation or calculation linkbases. Revisit if full validation is wanted.

**Mapping.**
- 3-month duration → quarter fact; 12-month Apr–Mar duration → annual
  fact; 6/9-month YTD is skipped.
- An instant goes to the period ending that day (31 Mar → annual).
- Dimensional (segment / line-item) contexts are ignored.
- `total_debt` = BorrowingsNoncurrent + BorrowingsCurrent, only when both
  are reported.
- EPS prefers "continuing and discontinued", falling back to
  "continuing" only.

**Point in time.** `known_at` = NSE broadcast date. Filings are applied
oldest first, so later revisions become restatements
(ADR-001 rules).

**Basis.** Consolidated is preferred. Standalone is used only for periods
with no consolidated filing. `facts_frame(consolidated=None)` returns this
"headline" basis.

**NSE data defects found and handled** (with tests):
1. Some legacy annual filings label the full-year context `FourD` with
   the Q4 dates (Jan–Mar) while holding full-year values. The naive
   parse loses the annual figure, or could store it as a quarter.
2. Older `_WEB.xml` files reference headline contexts `OneD`, `FourD`
   and `OneI` without defining them.

Fix: each filing also *declares* its periods as facts
(`DateOfStart/EndOfReportingPeriod`, keyed by context). Declared dates win
for headline contexts, and an undefined `<X>I` instant takes the declared
end date of `<X>D`. `PARSER_VERSION` is part of the change-detection hash,
so a parser fix forces cached files to be re-parsed.

## ADR-005 — PDF extraction and the XBRL-vs-PDF cross-check (2026-11-26)

**Extraction** (`finsight/ingest/pdf_financials.py`, PyMuPDF only; Docling
was not needed). From each annual report it reads the consolidated
Statement of Profit and Loss.

Page choice:
- Score the pages, keep those that mention "consolidated", and require the
  page's own figures to pass total income = revenue + other income.
- Among valid pages, take the **largest revenue**. Consolidated is never
  below standalone, and this rejects standalone tables and summary pages.

Rows:
- Rows are rebuilt from word coordinates. Labels are matched with spaces
  removed, because some fonts split words ("total in come").
- The last two numbers on a row are the current and previous year.
- The unit (crore / million / lakh) is read from the page.

Defects handled:
- **Glyphs lost by the font** (TCS FY2026 bold rows: "2,71,423" → "2,1,423").
  Every number must have valid Indian or Western grouping; malformed ones
  are marked `Corrupt` and dropped, never guessed.
- **Glyphs mis-mapped** ("ϰ" for 4 in TCS FY2025): fixed by a translation
  table.
- **Split numbers** ("2," "59," "286"): joined when the gap is under 6 pt.
- **Statement continued overleaf** (Infosys EPS and owners): the next page
  is scanned for those rows.
- **No exceptional items, so no "profit before tax" line** (Persistent
  FY2025): the pre-exceptional line is PBT only when the page has no
  exceptional-items line.

Results statements (`FY<YYYY>_Q<n>_results.pdf`) use SEBI's fixed column
layout. They are often OCR'd scans, so a row is used only if every
column is a clean number.

**Point in time.**
- `known_at` = the report's publication date: the exchange cover-letter
  date, else the PDF creation date, else FY end + 120 days.
- The basis is recorded in `source_ref`, together with the file and page.
- Re-presenting a figure in a coarser unit (₹ million → ₹ crore) is
  rounding, not a restatement: `upsert_fact(tolerance=…)`.

**Cross-check** (`finsight/crosscheck.py`):
- Each PDF fact version is compared with the XBRL version **known on the
  same date**. Tolerance is 0.05% or ₹1 crore; EPS uses 0.011.
- Mismatches go to `data_quality_flags` (`xbrl_pdf_mismatch`) with both
  values and refs.
- An exact power-of-ten ratio means a units slip, so `prefer='pdf'`.
- Reviewed explanations live in `config/known_data_issues.yaml`: data, not
  code, and values are never edited.

**More results-PDF defects** (added after BSE and Coforge):
- **Text drawn twice to fake bold** (BSE: "revenue revenue", "941941"):
  words with the same text within 2 pt are de-duplicated.
- **Leading row numbers** ("1 Revenue from operations") are stripped from
  labels.
- **"Refer note 9" numbers** are dropped when the row has one number more
  than there are columns.
- **OCR comma/period swaps** ("1,647" → "1.647") give a well-formed but
  wrong number, so rows whose values differ by more than 100× are
  rejected.
- **Unit missing on the page:** the document's single unit is used, but
  marked `unit=inferred`. Such values never trigger the automatic
  power-of-ten "prefer PDF" rule, because a wrong unit would produce that
  same pattern.

**Never mix versions within a period.**
- Restatements and regroupings (BSE note 12; Coforge after the Cigniti
  amalgamation) are *recorded* as `source='pdf'` facts and *explained*,
  but readers keep the original XBRL set for those periods.
- Taking a regrouped revenue alongside an un-regrouped total income
  breaks the period's own arithmetic, and the identity check caught
  exactly this.
- `prefer: pdf` is reserved for clear filing errors: units slips, values
  filed as 0, and rounding.

**Reader rules** (`facts_frame`):
- Default priority is xbrl > pdf > yfinance.
- For keys flagged `prefer='pdf'`, the PDF value is used.
- For keys flagged `xbrl_suspect` with `prefer='exclude'`, the XBRL value
  is dropped. Missing is better than wrong.

## ADR-006 — Reader rules in SQL; data-layer optimisation (2026-11-26)

**One source of truth.** The reader rules moved from Python into the SQL
function `headline_facts(d, basis, p_symbols, p_metrics)` (migrations
002–004), and `facts_frame` now calls it. The Quant Agent's SQL and the
Python code can no longer disagree.

**Verification.** Before the Python copy was deleted, both implementations
were compared on the full real dataset: 4 dates × 3 bases, up to 14,021
rows each, with **identical** results.

**Performance** (14k facts):

| Query | Before | After |
|---|---|---|
| Per-company read | 31–61 ms | 24 ms |
| Per company + metric | 15–47 ms | 9 ms |
| Full read | ~400 ms | ~330 ms |

- The full read's time is mostly building the pandas DataFrame; the SQL
  itself takes about 95 ms.
- JIT is off for the function (it cost ~25 ms and never paid back).
- Because a function with `SET` is not inlined, filters are passed in as
  parameters. The symbol filter runs first (it is the window's partition
  key). The metric filter runs *after* the headline-basis decision, so
  filtering never changes which basis a company gets (tested).

**Other changes.**
- Indexes on flag lookups and on `prices(date)`.
- A `facts_current` view.
- `scripts/maintain_db.py`: prunes redundant ingest-run log rows (keeping
  the latest run and the latest ok run per target), then runs
  `VACUUM ANALYZE`. Before its first run, Postgres had never analysed
  `prices` or `companies`.

**Price data** (`scripts/check_prices.py`). Across 58,193 rows: 0 invalid
values, 0 gaps, 0 stale series. Two findings:
- **CDSL listing day (2017-06-30):** not adjusted by Yahoo for the later
  1:1 bonus, so day 2 shows a false −49.9%. The row is kept in `prices`
  but excluded from the new `prices_clean` view, which analysis should
  read.
- **Coforge, 2020-03-23:** a −24%/+18% swing, judged genuine (COVID crash;
  NIFTY IT −9.6% the same day).

## ADR-007 — Governance data (2026-11-26)

Five tables (migration 006), each with `known_at` so governance features
are point-in-time.

| Table | Source | Notes |
|---|---|---|
| `shareholding` | NSE shareholding master, plus each quarter's SHP XBRL | promoter / public / employee-trust %, promoter pledge / NDU / other-encumbrance declarations; a revision is a new `record_id` |
| `pledge_snapshots` | NSE pledge database (SAST) | the API serves only the latest snapshot, so history accumulates across loads; it holds two *different* measures, see the correction below |
| `audit_reports` | the results XBRL already cached (no new downloads) | `AuditorsFirmName` and `DeclarationOfUnmodifiedOpinionOrStatementOnImpactOfAuditQualification` per filing; older legacy files lack these, so they stay NULL |
| `board_snapshots` | SEBI Integrated Filing → Governance XBRL (2025+ only) | directors counted once per DIN (committee contexts repeat DINs); independence from board positions; compliance answers; investor complaints |
| `governance_events` | NSE announcements, plus events derived from `audit_reports` | see below |

**Event types.** Announcements (2018 onward) are classified by **fixed
keyword rules only**; announcement text is never treated as instructions.
- `auditor_resignation`, `auditor_appointment`, `auditor_change`
- `exchange_clarification`: the exchange's query and the company's
  reply, kept separate so they are not double-counted as resignations
- `auditor_firm_renamed`: e.g. conversion to an LLP
- `scope`: company or subsidiary

Derived events:
- `auditor_firm_changed`: consecutive *audited annual* reports with
  different normalised firm names. `auditor_key()` drops brackets,
  "formerly known as…", city suffixes and LLP / Co / Associates, and joins
  initials (B S R → bsr).
  - Simplification: sibling firms of one network share a key.
- `modified_audit_opinion`

**Correction to the first version (migration 007).** NSE's
`numSharesPledged` / `percSharesPledged` count shares pledged in the
depository system by **any holder**, mostly investors' margin pledges, and
are *not* promoter pledges. The first version stored them as promoter
pledges, which produced 14 false "conflicts".

Promoter encumbrance is `totPromoterShares` / `percPromoterShares` /
`percTotShares`, verified against the companies' own SHP declarations:
- **Mphasis:** 58.3M shares = 100% of promoter holding encumbered;
  the SHP says "Yes".
- **Infosys, TCS, Tanla:** 0 encumbered; the SHP says "No".

The columns are now `promoter_encumbered_*` and `depository_pledged_*`.

**Source conflicts are surfaced, not resolved.**
`scripts/check_governance.py` flags `pledge_sources_disagree` when the
pledge database's *promoter* encumbrance and the company's own SHP
declaration disagree for the same quarter. After the correction:
**0 conflicts**.

**Unverified event.** CAMS (results filed 2024-05-09) declares a
"Statement on impact of audit qualification" in XBRL. It is recorded as
filed, but has not been checked against the PDF.

**Not covered (TODO).** NSE has no API for related-party transactions;
they live in annual-report notes and half-yearly RPT PDFs. Board data
before 2025 (the pre-Integrated-Filing corporate governance reports) is
also not loaded.

**Derived metrics** (in the ratio engine, not stored):
- Operating EBIT = PBT + finance costs − other income − exceptional
  items. A missing exceptional figure is read as "none reported".
- EBITDA = EBIT + depreciation.

## ADR-008: Document index for RAG (Phase 2, step 1)

**Date:** 2026-11-28. **Status:** accepted.

**Scope.** Only the 5 `doc_coverage` companies are indexed: 40 documents
(2 annual reports + 6 call transcripts each), 11,554 chunks. The loader
raises `NotCovered` for any other company. The `rag_chunks` view joins on
`companies.doc_coverage`, so a flag turned off hides that company at once.
`retrieve()` returns `status = no_documents` with an explicit reason for
those companies, and never a nearby chunk from another company (CLAUDE.md §4).

**Schema (migration 008).**
- `documents`: one row per file version (sha256 + chunker version). Old
  versions are kept with `is_current = false` so an audit trail can still
  resolve them.
- `doc_sections`: parents. In an annual report, a section runs from one
  heading to the next. In a transcript, it is a speaker turn.
- `doc_chunks`: children. Each holds verbatim text, the page, the
  speakers, an `injection_suspect` flag, a bge-small `vector(384)` (HNSW,
  cosine) and a generated `tsvector` (GIN).

**Chunking (`finsight/rag/chunking.py`).**
- **Fixed before any eval run and never tuned on the eval set.**
  Changing it bumps `CHUNKER_VERSION`.
- About 220 words per chunk, capped at 320. Pieces under 40 words merge
  into the previous chunk on the same page.
- **A chunk never crosses a page**, so every hit carries an exact
  page citation.
- Running headers/footers are removed: lines in the top or bottom 12% of
  the page that repeat on at least 30% of pages. Bare page numbers are
  removed only in those margins, so table cells survive.
- Headings: lines in a font at least 1.35× the body size. The PDF
  bookmarks are not used: TCS and Persistent FY25 have none, and the others
  hold file-merge names.
- Speakers: "Name:" or a recurring name-only line (Infosys format).
  A name needs at least 2 words (Moderator/Operator excepted), which
  rejects broken lines such as "YoY" or "AI" (seen in HCL).
- Text uses the PDF's own space characters (`TEXT_INHIBIT_SPACES`).
  PyMuPDF's gap-based spacing turned TCS's letter-spaced fonts into
  "C onsol i d ated" in 23% of its chunks. A page with no real spaces falls
  back to gap-based spacing.
- **Shifted-glyph fonts** (TCS FY2025 has no ToUnicode map) are partly
  decoded. Digits U+03EC–U+03F5, a few punctuation marks and ₹ are
  checked against published figures: "2ϱϱ,32ϰ" = 2,55,324. Scrambled
  letters are left as they are rather than guessed.
- `known_at`:
  - transcripts use the **call date printed on the first pages** (all 30
    found);
  - annual reports use the exchange cover-letter date, else the PDF
    creation date.
- **Prompt injection (rule 7).** Instruction-like text is flagged and kept
  verbatim as data. The current corpus has 0 flags, after word-boundary
  fixes removed false hits such as "contr*act as a* lease".

**Embeddings.** bge-small-en-v1.5 on the GPU, normalised. Queries get the
bge instruction prefix. Passages get a short context header (company,
document label, and section or speakers); the stored `text` stays verbatim.

**Retrieval (`finsight/rag/retrieval.py`).**
- `dense`: pgvector with HNSW `iterative_scan = strict_order`, so filters
  don't starve the top-k.
- `bm25`: Postgres full-text, OR over the query terms, `ts_rank_cd`. This
  is not true BM25.
- `hybrid`: RRF (k = 60) over 50 candidates from each.
- `as_of` keeps only documents public on that date.

**Eval (`eval/run_eval.py`).**
- A hit means the **exact cited page** is in the top k.
- Company routing is oracle (the row's `symbol`), so this measures
  retrieval only.
- The first results are low: dense recall@5 = 0.12, though the cited
  *document* is in the top 5 for 76% of questions. One likely reason is
  that a figure appears on many pages of an annual report (highlights,
  MD&A, board report, statements) while the eval credits only one. This
  is reported as it is, not tuned away.

## ADR-009: Document index v3, exact dates, real BM25, answer stage (Phase 2)

**Date:** 2026-11-29/30. **Status:** accepted. Supersedes parts of ADR-008.

**What ADR-008 got wrong** (found by review, not by tuning on the eval):
- HCL's "split words" were our bug: the PDF keeps real spaces at the edges of
  text fragments, and the old code stripped them.
- Line-end hyphens were always removed ("forward-/looking" became
  "forwardlooking").
- 140 chunks were longer than the 512 tokens the embedder and reranker read
  (one had 8,227), so their tails could not be found.
- "bm25" was Postgres `ts_rank_cd`, which has no IDF. Those results are
  renamed `pg_fts` in the README.
- "30/30 call dates" was wrong. Where a transcript carries a cover letter, the
  date taken was the letter's, not the call's. And a call date is not the day
  the transcript became public.
- "Speaker tagging works for all 5 companies" was never measured. One
  Persistent transcript was barely split, and roles did not exist.

**Page reading (`layout.py`).** Fragments on one line are joined raw.
Hyphens at line ends follow the document's own vocabulary. One-character
ligatures are expanded (the embedder treats a word containing one as
unknown). Calibri without a ToUnicode map is decoded from the glyph numbering
of the Calibri fonts shipped with Windows; all five styles agree, and 0
scrambled characters remain. One report (HCL FY2025) loses the letter t in
some ligatures: 74 words are repaired from a fixed list, each with a single
possible spelling that other reports use.

**Tables.** PyMuPDF's `find_tables` took 4.6 s a page (about 5 hours) so rows
are rebuilt from baselines and numeric columns. 2,720 tables / 32,070 rows are
stored in `doc_tables` / `doc_table_rows`. Check against Phase 1's verified
figures: 140 of 140 are in a row, 138 under the expected label (the other 2
are Persistent's "Profit before exceptional items and tax").

**Content check.** About 0.05% of digits on report pages are missing from the
chunks (over-long repeated headers).

**Chunks** are sized in tokens (target 300, max 420). Consecutive pages with
the same running title are one section. Pages inside the financial
statements are labelled consolidated or standalone. A context header
(company, document, basis, section or speaker) is searched by every retriever
and never cited.

**Speakers.** Labels seen: "Name:", "Name, Firm:", a bold name line, a name
column, and one-word names. A label seen once must be announced, listed,
titled or bold. Check: 272 of 279 names the moderators announce are found as
speakers; the rest include two people who asked by chat and words that are
not names. Roles (management / analyst / moderator) use full names, so the
CEO Sandeep Kalra is not confused with the analyst Sandeep Shah. A role no
transcript settles stays unknown.

**Dates.** `config/document_dates.yaml`: 38 of 40 documents carry the time of
the exchange filing, 1 its cover letter, 1 the PDF creation date. `known_at` is
the day a document became public; `event_date` is the day of the call. Phase 1
PDF facts use the same dates; the cross-check is unchanged (258 pairs, 225
match, 33 explained, 0 open).

**BM25** is Okapi (k1 = 1.2, b = 0.75) over the terms Postgres stems, in SQL.
Document frequencies come from the whole index, including for `as_of`
queries.

**Development set.** `eval/dev/`: 150 machine-written questions from random
pages the eval does not cite (a test checks this). It exists so that
settings are never chosen on the eval. It is easier than real questions and
favours BM25, because each question was written from its passage.
- Reranker scores saturate: 147 of 150 right-company questions score above
  0.9, but so do 84 of 150 asked of the wrong company. Corrective retrieval
  therefore searches again below 0.90 and reports low confidence below 0.50,
  and that score is only a weak abstention signal.
- Rule fixed before the rewriting rungs were scored: rewriting becomes the
  default only if recall@5 on the development set rises by at least 0.02 and
  MRR does not fall.

**Answer stage (`answer.py`).** Sources are pages (a hit plus the rest of its
table and its neighbours). Code rejects a draft that cites nothing, cites a
source that does not exist, or contains a figure missing from the sources it
cites. Arithmetic is requested by the model and done by code. One retry, then
abstain. Known limits: figures are matched by value, not by unit, sign or
label, so a real figure attached to the wrong line passes this check. The
Phase 5 Verifier has to cover that.

**Outcome.** Development set: hybrid+rerank 0.833 recall@5, with rewriting
0.84; MRR 0.646 and 0.645. Rewriting
failed the rule, so `hybrid+rerank` is the default, although rewriting scored higher on the eval afterwards.

**Changes prompted by the eval run, not re-scored on it** (re-scoring would
flatter them; new questions are needed):
- comparisons search each company separately in every rerank configuration;
- a refusal about a fiscal year after the latest held document is labelled
  `future_period` by code;
- `holdings` respects `as_of`.

**Judge.** It is now given the reference's unit and period. The first grading
(without them) is kept as `..._judge-v1.json`.

## ADR-010: Fine-tuned reranker becomes the default; fine-tuned embedder rejected (Phase 3, 2026-12-07)

**Context.** Phase 3 asks for an embedding fine-tune and a reranker fine-tune, each measured before and after.
The training data is 1,000 questions written by `qwen3:4b`, one per passage. The development set came from the
same generator, so it favours whatever learns that generator's style.

**Rule, fixed before training.** A model is adopted only if development-set recall@5 rises by at least 0.02
through the full `hybrid+rerank` pipeline. `eval/questions_new.csv` is then scored once. (This is the rule used
for the Phase 2 rungs.)

**Decision.**
- **Reranker (LoRA r = 16 on bge-reranker-base): adopted.**
  - Development set: recall@5 0.833 → 0.927.
  - Held-out set: recall@5 0.75 → 0.94 and MRR 0.62 → 0.77.
  - It is the default when `models/bge-reranker-finsight/` exists. Otherwise the base model is used.
    `FINSIGHT_RERANK_MODEL` overrides either.
  - Results record `rerank_model` with a repo-relative name, never a local absolute path.
- **Embedder (full fine-tune of bge-small): rejected.**
  - Through the full pipeline it adds +0.007 with the base reranker and +0.013 with the tuned one.
  - Dense recall@5 on the held-out questions is unchanged (0.50).
  - The index stays on the base embedder.
- **Index guard.** Dense and hybrid search now refuse to run when the stored vectors come from a different
  embedder than the query (`IndexModelMismatch`). Switching `FINSIGHT_EMBED_MODEL` without re-embedding used to
  return poor results with no error.

**Consequences.**
- The tuned reranker's scores separate right-company from wrong-company questions far better. On the development
  set, wrong-company questions scoring ≥ 0.9 fell from 84 to 5 of 150. That makes the score useful for Phase 5
  abstention.
- The corrective thresholds (0.90 / 0.50) were kept and that rung has not been re-scored with the new reranker.
  Re-check both before relying on them.
- A fresh clone without `models/` silently runs the base reranker. Every result file records which reranker
  was used.

**Addendum 2026-12-09: reranker v2.** Eval set 3 cited pages that 10 of the 1,000 training pairs came from (±1),
including the exact table that H001 asks about.
- **Decision:** remove those pairs and retrain, rather than score the affected rows separately. The reason: every
  set-3 row then counts normally, and the cost was one hour of GPU time.
- **Also fixed:** hard negatives are now filtered the same way. Previously only the gold page was excluded, so an
  eval page could appear in training as a negative. Eval sets are listed once in `finsight/evalsets.py`, so the
  next set cannot be missed.
- **Result:** development recall@5 0.933 (v1 0.927, base 0.833); adopted under the unchanged rule. On held-out
  `questions_new`, scored once for reporting: recall@5 unchanged at 0.94, but recall@1 fell from 0.63 to 0.50.
  Recorded in the README, not hidden.
- **Consequence:** v1 is retired (kept in `F:\FinSight\models\bge-reranker-finsight-v1\` (backup; removed from C: 2026-12-13)). The same day, 4 of 450 sentiment
  sentences were removed for the same reason and the sentiment model was retrained.

**Addendum 2026-12-12: reranker v3.** The same procedure for eval set 4:
- 9 of 990 pairs on set-4 pages (±1) were removed, leaving 981.
- Development recall@5 0.927 (v2 0.933), nDCG@10 equal.
- Adopted; v2 kept in `F:\FinSight\models\bge-reranker-finsight-v2\` (backup; removed from C: 2026-12-13).

## ADR-011: The Phase 5 multi-agent system (2026-12-09)

**Context.** Phase 5 joins the data layer, the RAG pipeline and the engines into one system that answers a free
question with verified citations, and abstains when it cannot. Hard rules apply: every number comes from a tool
(rule 2), document text is data (rule 7), and companies without documents get no commentary (§4).

**Decisions.**
- **The Planner is deterministic first.**
  - Companies come from a fixed alias list. Ambiguous short forms are case-sensitive and guarded: "LTM" can mean
    "last twelve months", and "BSE" can be the exchange.
  - The coverage split comes from `companies.doc_coverage`. Intents come from cue words.
  - The local LLM is asked only when no cue matches, and it may choose only data sources (financials, ratios,
    prices, governance, documents), never an analysis engine. On the development set it sent one question to
    all seven tools.
  - Speculative questions, and questions about a fiscal year after the latest in the data, are refused before
    any tool runs.
- **The Quant Agent has its own LOGIN role** (`finsight_quant_login`, migration 012). It is a member of
  `finsight_quant`, read only by default, with a 5 s statement timeout and search path `quant`. Generated SQL
  still goes through the static check, a READ ONLY transaction and SET LOCAL ROLE. Without a password in `.env`
  it falls back to the app connection under those same layers, and the audit records which connection was used.
- **Questions with `as_of` skip text-to-SQL.** The `quant` views are "as known today"; the ratio engine and fact
  reader are point in time, so they serve those questions.
- **The reranker score is logged, not used to abstain.** The development threshold was set on synthetic,
  passage-specific questions, and natural questions score an order of magnitude lower on relevant passages (the
  README gives the numbers). Its purpose, catching a question asked of the wrong company's documents, is met by
  code: retrieval is restricted to the companies the question names. Whether the passages answer the question is
  for the Writer (which must refuse) and the Verifier.
- **The Verifier is code, not an LLM.**
  - Checked per sentence: figures must be in the evidence that sentence cites or in the question; arithmetic is
    redone in code (`rag.answer.compute`); commentary must cite a document page or an engine, and must never be
    about a company without documents.
  - A rejected draft goes back to the Writer with the problems named, at most twice; then FinSight abstains.
  - A refusal text with an unsupported figure is replaced.
  - The coverage reason decided by code outranks the Writer's refusal reason.
- **Coverage notes are written by code, never by the LLM.** The Writer's own version of such a sentence is
  dropped, so the §4 wording is exact.
- **Audit and replay.**
  - `answer_audit` stores the whole state: plan, evidence, tool and LLM calls, drafts with verdicts, document
    SHA-256s, chunk ids, versions and the git commit.
  - `replay` reruns the question and diffs it part by part, so a changed answer names its cause: a restated
    figure, a new document version, or a new prompt.
- **Model routing:** Writer and text-to-SQL on the hosted model (Gemini, then Groq), the router fallback on
  local `qwen3:4b`, and `finsight-sql` first once it exists in Ollama.

**Consequences.**
- On the main eval set, 25 of 25 answerable questions were answered: 15 correct, 3 partial, 7 incorrect. The
  failures are listed in the README.
- The known weakness is now measured: a figure checked by value can sit next to the wrong words (Q022, Q023).
  A label- and direction-aware check is the next step for the Verifier.
- Each process loads the embedder and reranker once (about 40 s). Phase 6's API keeps them loaded.

## ADR-012: Automatic data updates (2026-12-09)

**Context.** Deepak asked for the data to update itself, and for FinSight to tell him when it cannot. Every
loader already existed and was idempotent. Nothing ran them on a schedule, and new transcripts and annual reports
were still found by hand.

**Decisions.**
- **One orchestrator, `finsight/update.py`, run by `scripts/update_all.py`.**
  - It runs the existing scripts as subprocesses, each with its own timeout and log. A failing step never stops
    the others.
  - The database is compared before and after the run, so the report lists exactly what is new.
  - Governance events are compared by content, because the derived audit-opinion events are re-inserted on every
    run.
  - A script that prints `FAILED` for a company counts as failed, even when it exits 0.
- **Scheduling uses Windows Task Scheduler,** with no new dependency or service.
  - The task runs `pythonw.exe` (no window) daily, catches up after the laptop was off, and is limited to 3 hours.
  - If Postgres is down, the update starts Docker Desktop and waits for it.
- **Documents are searched for from what should exist, not from what was filed.**
  - Every quarter whose results are in the database (and that is newer than the newest transcript held) should
    have a transcript.
  - A candidate filing must be filed from the results day to 30 days after it, and its printed call date must be
    within −2 to +7 days of the results.
  - An earlier design took the first transcript filing in each quarter. On the cached data it would have picked
    Persistent's 3 July 2026 investor-call transcript for Q1 FY2027.
  - Annual reports come from NSE's annual-report list (latest upload first) and must look like that company's
    report for that fiscal year.
- **A person is asked, not guessed for.**
  - A transcript still missing 10 days after the results becomes a "needs you" item, and so does an annual report
    not listed by 30 September.
  - Each item carries the links that were checked and the exact standard file name to save.
  - A Windows notification fires on new data, on a failure, or when the "needs you" list changes. An unchanged
    list repeats weekly.
- **Safety.**
  - Only `https` links on NSE hosts are downloaded.
  - A file that fails its check is never saved, and its link is remembered so it is not downloaded every day.
  - PDFs are only read with PyMuPDF (rule 7).
  - Governance asks NSE for this and last year's announcements only (about 50 requests instead of about 230).
    This keeps the request rate low, as `docs/licences.md` asks.
- **Infosys files two calls in one PDF:** the media call (journalists) and the earnings call. `earnings_call_only`
  keeps only the earnings call, matching the hand-collected copies, which kept the media call in `_extra/`.

**Consequences.**
- The design was checked live by hiding held files: 7 of 7 documents were found and matched the hand-collected
  copies in content, and the one transcript never filed on NSE (Persistent Q1 FY2027) became a "needs you" item.
- Saving a new document changes two tracked files, `config/document_dates.yaml` and
  `config/document_sources_auto.yaml`. The report says to commit them.
- New quarters enter retrieval and the Quant Agent's views the same evening. The eval sets still cite fixed files
  and pages, but retrieval scores can shift as documents are added, because more of a company's documents compete
  for the top places. Compare eval runs only over the same index contents.

## ADR-013: Verifier v2 checks the words around each figure (2026-12-11)

**Context.** Verifier v1 matched figures by value only. A figure that is somewhere in the cited evidence passed,
whatever the sentence said about it. In the Phase 5 eval, Q022 said Infosys's dividend "increased" from ₹46 to
₹43, and it passed. A test run also showed the reverse risk: every check that rejects a good answer turns it into
a retry or a refusal.

**Decisions.**
- **Three checks, in code (`finsight/agents/claim_checks.py`), each fired only by a clear contradiction.**
  - **Direction.** "increased/fell ... from A to B" (or "to B from A") must agree with A against B. The direction
    word is the last one in the same clause; negated words, losses in brackets and mixed units are skipped. A
    calculation code did (`{c1}`) must agree with the verb in front of it ("rose by {c1}" with a negative value is
    rejected), which also catches a and b swapped.
  - **Label.** The metric a sentence gives a figure as (a fixed vocabulary of about 30 names, specific before
    general: "profit before tax" is not "profit") must not differ from the metric at *every* place that figure
    occurs in the cited evidence. A place is the figure's line, plus its column header in a ' | ' table (SQL
    results and ratio tables); a SQL figure with neither falls back to the metric names in the SQL. A place with
    no metric name is unknown, never a contradiction. Figures that are also in the question are not judged.
  - **Unit.** A figure given as a percentage that the evidence has only as an amount, or the reverse; unknown
    units are skipped.
- **Tuned on development data only:** a replay of the stored drafts of questions in no eval set, a mutation test
  (one planted error in drafts both versions accept), and a live development run against v1 at the same commit.
- **`FINSIGHT_VERIFIER=v1`** switches the new checks off, for A/B runs; `versions()` records which ran, and
  `run_agent_eval.py` tags v1 result files.

- **The sign of a calculation is judged only for percent changes** (changed after the set-3 run; see below). A
  difference with its figures swapped keeps its size, and "a decline of {c2}" with a positive c2 reads correctly.
  A percent change with its figures swapped has the wrong base, so its number is wrong.

**Consequences.**
- Development, final checks: 0 new rejections on 129 replayed drafts; identical answers to v1 on 30 live
  questions; planted label errors caught 18/35 (v1 0/35). Planted direction (4) and unit (3) errors were mostly
  in sentences the checks do not cover, so their behaviour rests on the unit tests.
- **Eval set 3, one run each (README):** v1 12 correct / 2 partial / 6 incorrect of 20 answered; v2 as first
  run refused H004 and H006 and was otherwise the same. Both refusals were false alarms of the difference-sign
  check on correct sentences; both answers were wrong for other reasons, so accuracy when answered rose from
  0.60 to 0.67 by luck. After the fix (not re-scored), the stored set-3 drafts all pass, so on set 3 v2 equals
  v1. **v2 caught no real error on set 3.** It stays the default because it removes a known class of error (the
  Q022 kind; label mismatches) at no measured cost.
- The judge (Groq strict JSON schema) returned an empty generation on one set-3 prompt; the eval harness now
  falls back to plain JSON for that error only.
- **Not caught, by design:** a figure from the wrong row whose label is copied correctly (Q023: "Americas" where
  the reference means North America), periods (table columns carry the year in a header the passage may not
  repeat), and labels outside the vocabulary.
- A label written loosely ("revenue margin" for net margin) still passes when it shares one name with the
  evidence ("margin"). Precision was preferred to recall.

## ADR-014: Tracing and the hosted demo (2026-12-12)

**Tracing (Langfuse Cloud, SDK v5).**
- One trace per question. The root is an `agent` observation; each graph node is a typed child (chain, tool,
  retriever, agent, guardrail); each LLM call is a `generation` with its model and tokens.
- Parents are passed explicitly through a ContextVar set inside each node, not through OpenTelemetry's ambient
  context. `graph.stream()` is a generator, and the API resumes it on different threads, where an attached
  context would leak or be detached in the wrong place. Trace attributes (session, tags, environment) are
  re-applied with `propagate_attributes` around each child's creation; the span processor reads them at span
  start.
- Tracing is optional and must never change an answer:
  - it is off without keys and in tests;
  - every SDK call is wrapped, and failures are logged and skipped.
- Reads use the v2 observations API: the legacy `/api/public/traces` now answers 410.

**Hosted demo (Hugging Face Docker Space).**
- One container runs Postgres, FastAPI and Streamlit, because a Space exposes a single port and the free tier
  has no managed database. Postgres listens on 127.0.0.1 only; its passwords are random per start.
- **What ships** (`finsight/demo_data.py`): figures, prices, data-quality flags and governance tables.
- **What does not ship:**
  - PDFs, raw XBRL/NSE files, document chunks and tables, BM25 terms;
  - guidance extracted from transcripts;
  - audit records and loader logs;
  - raw NSE pledge replies (`raw` is emptied).

  The staging script refuses forbidden file types, files over 8 MB and any secret value before upload.
- **Every company has `doc_coverage = false` in the demo.** That is true there (no documents ship), so the
  existing, code-enforced coverage rules decline commentary questions; only the wording says "hosted demo".
  No second coverage mechanism was added.
- **No local LLM:** Gemini first, then Groq. `OLLAMA_HOST` points at a closed port, so local fallbacks fail
  fast. Agent runs are capped at 30 per rolling hour across all visitors, to protect the free quotas.
- The image has no PyTorch: the demo path imports none of the model code.
- The Space is created **private**. Making it public is Deepak's decision (NSE terms: ADR in
  `docs/licences.md`).
