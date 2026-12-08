# Eval set: `questions.csv`

**Deepak writes every row of this file.** Questions and answers are copied by
hand from the source documents, and code never generates them
(CLAUDE.md rule 1). The same set scores every retrieval step in Phase 2, so
it must also never be used for training or tuning (rules 3 and 5).

Start with 15 rows and grow towards ~100 over time.

## Columns

| Column | Required | What to put | Allowed values / format |
|---|---|---|---|
| `id` | yes | unique id | `Q001`, `Q002`, … |
| `question` | yes | the question as a user would ask it | free text |
| `answer` | if answerable | the correct answer, **as written in the document** | e.g. `2,67,021` or a short phrase |
| `also_accepted` | no | another reading that also counts as correct, when the question allows two (decided 2026-12-05 for Q002, Q003, Q009, Q020). The answer scorer accepts either. | text |
| `answer_type` | yes | kind of answer | `number`, `text`, `list`, `yes_no` |
| `unit` | for numbers | the unit the document uses | e.g. `INR crore`, `INR million`, `%`, `INR per share`, `people` |
| `symbol` | yes | company (several: separate with `;`) | answerable rows: `TCS`, `INFY`, `HCLTECH`, `PERSISTENT`, `PAYTM` (the companies with PDFs); unanswerable rows: any of the 26 |
| `fiscal_period` | yes | period the question is about | `FY2026`, `FY2026Q2`, … (Indian FY; Q1 = Apr–Jun) |
| `source_file` | if answerable | file under `data/pdfs/` | e.g. `TCS/FY2026_annual_report.pdf` |
| `page` | if answerable | page number **shown in the PDF viewer's toolbar** (1 = first page of the file), *not* the number printed on the page | integer |
| `source_quote` | if answerable | a short phrase (5–20 words) copied **exactly** from that page, containing or right next to the answer | text |
| `question_type` | yes | what skill it tests | `lookup`, `calculation`, `comparison`, `trend`, `management_commentary`, `unanswerable` |
| `answerable` | yes | can the documents answer it? | `yes` / `no` |
| `refusal_reason` | if `answerable=no` | **why** FinSight must refuse (the eval checks the reason, not just the refusal) | `future_period` (hasn't happened yet), `no_documents` (company has no PDFs, see CLAUDE.md §4), `not_in_data` (period outside FinSight's data), `speculative` (forecasts / investment advice) |
| `notes` | no | anything useful (e.g. "answer needs two pages") | free text |

`source_file` may also be `database` (answer comes from the XBRL fact database; the notes must say which figures) or a file under `<SYMBOL>/results/` (results filings and earnings releases). Neither is in the RAG index, so `run_eval.py` and `run_answers.py` skip those rows until the Phase 5 agents (Quant Agent, Research Agent) can use them.

### Tips

- **Mix the types.** Most rows should be `lookup`, but include a few of
  each other type:
  - `calculation`, e.g. a margin you work out from two figures (put the
    final number in `answer` and explain it in `notes`);
  - `comparison` (two companies) and `trend` (two periods);
  - `management_commentary` (what management *said* in a transcript).
- **Add 2–3 `unanswerable` questions** whose answer is *not* in any
  document. These measure whether FinSight correctly says "cannot answer
  reliably" instead of inventing a number. Set `refusal_reason`, and
  optionally write a reference refusal in `answer`. FinSight's wording will
  differ, so only the refusal and its reason are scored. Leave
  `source_file`, `page` and `source_quote` empty.
- **Add at least one commentary question about a company *without* PDFs**
  (any of the 21 besides TCS, INFY, HCLTECH, PERSISTENT, PAYTM). For
  example, ask what one of them said about its outlook. FinSight should
  refuse with a reason rather than guess. Mark it `answerable=no`,
  `question_type=unanswerable`, and put that company's symbol in `symbol`.
  (The validator accepts any of the 26 symbols for unanswerable rows.)
- **Use transcripts too**, not just annual reports.
- **For `source_quote`, copy-paste from the PDF** rather than retyping, so
  the validator can find it.

## Format example (placeholders only; not a real question)

```csv
id,question,answer,answer_type,unit,symbol,fiscal_period,source_file,page,source_quote,question_type,answerable,refusal_reason,notes
Q001,"What was <COMPANY>'s <metric> in <period>?",<value as printed>,number,INR crore,<SYMBOL>,FY2026,<SYMBOL>/FY2026_annual_report.pdf,<page>,"<exact words copied from that page>",lookup,yes,,
Q002,"<a question the documents cannot answer>","<optional reference refusal>",text,,<SYMBOL>,FY2026,,,,unanswerable,no,future_period,
```

## Check your file

```powershell
.venv\Scripts\python.exe eval\validate_questions.py
```

The validator checks:
- columns and allowed values, and that ids are unique;
- that the file exists and the page is within the PDF;
- that `source_quote` appears on that page. If it appears on a different
  page, the validator says which one.

## Changes to signed-off rows

- 2026-11-29: the `source_quote` of Q005, Q020 and Q023 had broken spacing from
  PDF copying ("eq uity"). Only white space was changed, by a script that
  checked every other character and cell stayed identical.
