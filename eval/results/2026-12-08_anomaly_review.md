# Review of the anomaly detector's flagged quarters (2026-12-08)

The source is `eval/results/2026-12-05_anomalies.csv` (IsolationForest, 3% contamination, 18 company-quarters flagged).
Its first run had already found one real data error, Paytm Q3 FY23. That quarter was excluded and is now confirmed
(see `config/known_data_issues.yaml`). This file reviews the other 18.

**Mechanical check, every quarter.** For each line (revenue, other income, employee cost, total expenses, PBT, net
profit, total income), the value was compared with the median of the two quarters on either side. A ratio of 5× or
more in either direction would point to a units slip like Paytm's.
- **Result:** no line in any flagged quarter is 5× off its neighbours.
- The single hit, Tanla Q3 FY20 PBT (−6.8 cr against a median of −54.8 cr), is a small loss near zero. There a ratio
  is meaningless, and its revenue and costs are in line.
- Together with the quarters-vs-annual and total-income identities (which hold for all of these), none of the 18
  shows a data error.

| Company | Quarter | What moved | Verdict |
|---|---|---|---|
| OFSS | Q1 FY27 | revenue 3,125 cr (+51% QoQ), then 1,907 in Q2 | **Real, verified.** Q1 FY27 press release (NSE, 2026-07-22) p.5: total revenues ₹31,252 mn; licence & cloud fees ₹13,661 mn vs ₹2,639 mn (+418%). A one-off licence deal. |
| LTM | Q3 FY23 | revenue +78% QoQ | **Real, known.** First quarter of the merged LTIMindtree. Growth across the merger is already treated as missing (`BASIS_BREAKS`). |
| BSE | Q1 FY24, Q2 FY24, Q1 FY25, Q4 FY25, Q1 FY21 | PBT and revenue jumps | No data error (mechanical check, identities hold). Consistent with BSE's rapid derivatives-driven growth from 2023, but **not checked against a filing**. Q4 FY25 is also covered by the results PDF cross-check (explained regrouping). |
| TANLA | Q4 FY19, Q2–Q4 FY20, Q1–Q2 FY21, Q4 FY24 | employee cost, other income, PBT swings | No data error by the mechanical check. Tanla's PBT is small and volatile around these years, so its ratios swing. **Cause not checked against a filing.** |
| PAYTM | Q1 FY25, Q3 FY25 | revenue −36% YoY; PBT swing | No data error. Q1 FY25 is consistent with the Paytm Payments Bank restrictions of early 2024, and Q3 FY25 with an exceptional item. **Not checked against a filing.** |
| COFORGE | Q2 FY25 | revenue +28% QoQ, other income | No data error. Consistent with the Cigniti consolidation, which is documented elsewhere in `known_data_issues.yaml` for later restatements. |
| ZENSARTECH | Q3 FY21 | other income ×3 QoQ, PBT ×4 | No data error by the mechanical check. **Cause not checked.** |

**Conclusion.** The detector's flags are mostly genuine business events: deals, mergers, regulatory shocks and
small-base effects. Only the Paytm Q3 FY23 flag was a data error. That makes the detector a useful triage tool, but
precision for data errors is low (1 of 19 flags). The README states this.
