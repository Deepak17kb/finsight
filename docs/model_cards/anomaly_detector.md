# Model card: statement-movement anomaly detector (`finsight/models/anomaly.py`)

## Summary
An IsolationForest that flags company-quarters whose financial-statement movements look unusual. **In use:** the
daily data update runs it on newly loaded quarters and lists any flag in its report as "worth a look before it is
trusted" (`finsight/update.py`). Unsupervised; refit on each run, so there is no saved model file.

## Intended use
- A data-quality net: catching filing errors that the rule-based checks miss.
- **Not for:** detecting fraud or judging companies. Most flags are real business events.

## Method
- Features: quarter-on-quarter and year-on-year change of revenue, employee cost, other income and profit before
  tax, plus the year-on-year change in PBT margin.
- `IsolationForest(n_estimators=300, contamination=0.03, random_state=0)` over all company-quarters with complete
  features (593 at the first run; about 3% flagged).

## Evaluation
- **First run found a real data error:** Paytm Q3 FY2023 XBRL is about 10× too small on every line (revenue 206 cr
  between 1,914 and 2,335). The rule-based checks missed it because Q1 FY23 is absent, so the quarters-vs-annual
  sum could not run. The results release later confirmed it; the quarter is excluded, not hand-typed.
- **All 19 flags reviewed by hand** (`eval/results/2026-12-08_anomaly_review.md`): 1 data error, 18 real business
  events (for example OFSS Q1 FY27, a real licence deal confirmed by its press release).
- Precision for data errors: **1 of 19**. Recall is unknown: there is no labelled set of filing errors.

## Limitations
- The contamination rate fixes how many quarters are flagged, whatever the data; it is a reading list, not a
  verdict.
- Two companies take most flags: Tanla (7 of the 18 in the first run, `2026-12-05_anomalies.csv`) and BSE (5).

## Licence and files
- scikit-learn (BSD-3). Code: `finsight/models/anomaly.py`, `scripts/find_anomalies.py`.
- Results: `eval/results/2026-12-05_anomalies.csv`, `2026-12-08_anomaly_review.md`.
