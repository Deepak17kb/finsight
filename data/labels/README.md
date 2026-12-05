# Sentiment labels (Deepak fills these)

`sentiment_todo.csv`: 300 sentences (30 per company x document type), made by
`scripts/extract_sentiment_candidates.py`. Pages cited by the eval sets are excluded (tested).

Fill the `label` column with exactly one of:

- `positive`: says things are good or getting better for the company (growth, margin up, strong demand, deal wins).
- `negative`: says things are bad or getting worse (decline, pressure, headwinds, losses, higher attrition).
- `neutral`: describes something without a good/bad direction (policies, definitions, plain facts, mixed).

Judge the sentence alone, as an investor reading it. If you are unsure, use `neutral` and write a word in `notes`.
Do not change any other column. Claude never fills `label` (CLAUDE.md rule 1).
