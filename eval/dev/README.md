# Development set (not the eval)

`synthetic_questions.jsonl` holds **machine-written** questions. A local LLM read one
random passage at a time and wrote one question that passage answers; the gold label is
that passage's page. Made by `scripts/make_dev_set.py`.

It exists for one reason: settings must never be chosen on `eval/questions.csv`
(CLAUDE.md rules 3 and 5). Thresholds and the default retrieval configuration are
chosen here, then the eval is scored once with them fixed.

- **Never report these numbers as eval results.** The questions were not reviewed by a
  person, they come from a small model, and each one was written from the passage it is
  scored against, which makes them easier than real questions.
- **No overlap:** pages cited by `eval/questions.csv` are excluded when the set is made,
  and `tests/test_rag_pipeline.py` checks it again.
- It is not training data and must not be mixed into `questions.csv`.

Score it with:

```powershell
.venv\Scripts\python.exe eval\run_dev.py
```
