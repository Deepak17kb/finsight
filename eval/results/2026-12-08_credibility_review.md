# Management credibility — hand check (2026-12-08)

Checked by Claude (AI), by reading every stored item against its quoted sentence. Results file:
`2026-12-08_credibility.json` (extractor `groq:openai/gpt-oss-20b guidance-v2 checks-v2`).

## Run 1 (checks v1): what went wrong

74 items were stored. Reading them showed the LLM mislabelled many sentences:
- net margin, EBITDA margin and net income as a share of revenue were labelled *operating margin*;
- software-segment growth, vertical growth and USD growth were labelled *revenue growth in constant currency*;
- analysts' questions were taken as management statements (e.g. "do we feel comfortable with … around 16% margins?");
- a full-year result restated at the Q4 call was labelled *guidance* ("FY26 … grew 3.1% … within the upgraded
  guidance band");
- point figures were labelled *guidance*: a midpoint ("suggesting 2.25%"), one deal's effect ("1% revenue growth
  … from that one deal") and an acquisition's margin impact ("approximately 0.7%").

## Checks v2 (added because of run 1)

- **Management only:** the sentence must occur in a management turn of the transcript, using the speaker roles from
  the document index.
- **Metric named in the quote:** constant-currency growth must say "constant currency" or "cc"; services growth must
  say "services"; operating margin must say "operating" or "EBIT" (bare "margin" counts only without net, EBITDA,
  gross, contribution, PAT or profit); tax rate must say "tax rate" or "ETR". Sentences about an "impact" are
  rejected.
- **Guidance must be a range**, for a fiscal year that has not ended at the call.
- **Conflicting actuals:** if the first report of a year gives two different values, the year is "ambiguous" and is
  not scored.
- A regex bug was found and fixed while re-running: `\b` had been written as a backspace character.

## Run 2: every stored item checked

130 candidate sentences gave 44 stored items: 33 guidance, 9 actuals, 2 aspirations.

| Rejection reason | Count |
|---|---|
| not a guidance or actual figure (LLM) | 28 |
| metric not named in the sentence | 24 |
| not said by management | 23 |
| guidance not a range | 3 |
| guidance year ended or out of range | 2 |
| impact, not a level | 1 |
| number not in the sentence | 1 |

**All 44 stored items are correct** (kind, metric, fiscal year and numbers match the quote; two long quotes, items
10 and 13, were read in full). Precision 44/44 on this run, by Claude's reading.

**Known misses (recall):**
- HCLTech FY27 Q1: "retaining our guidance of 1% to 4%" (revenue) does not say "constant currency", so the metric
  check drops it. The margin part of the same sentence is kept.
- HCLTech FY26 Q4: "EBIT margin guidance is 17.5% to 18.5%" is guidance for FY27, but the LLM dated it FY26, so
  it was rejected as a recap. The same guidance is captured from the FY27 Q1 and Q2 calls.
- HCLTech FY26 services growth of 4.8% was labelled guidance, not actual, so services guidance stays unscored.
  The sentence also does not say whether 4.8% is in constant currency.
- No FY26 tax-rate actual was found for Infosys, so its FY26 tax guidance stays unscored.

## Scores (FY2026, the only completed year with guidance in the documents)

| Company | Guidance statement (call) | Range | Actual (FY26 Q4 call) | Result |
|---|---|---|---|---|
| HCLTech | revenue growth cc (Q1, Q2) | 3–5% | 3.9% | hit, hit |
| HCLTech | revenue growth cc (Q3, raised) | 4–4.5% | 3.9% | **miss (below)** |
| HCLTech | EBIT margin (Q1, Q2, Q3) | 17–18% | 17.2% reported | hit ×3 |
| Infosys | revenue growth cc (Q1) | 1–3% | 3.1% | **miss (above)** |
| Infosys | revenue growth cc (Q2) | 2–3% | 3.1% | **miss (above)** |
| Infosys | revenue growth cc (Q3) | 3–3.5% | 3.1% | hit |
| Infosys | operating margin (Q1, Q2, Q3) | 20–22% | 21% | hit ×3 |
| Persistent | effective tax rate (Q1, Q2, Q3) | 22.5–23.5%, 22.5–23.5%, 20–24% | 22.6% | hit ×3 |

TCS and Paytm give no period-bound guidance in these transcripts (TCS: an "aspirational band" of 26–28%;
Persistent also states a 16–17% aspiration), so they have no score. FY27 guidance (15 statements) is pending, and
3 FY26 statements have no matching actual (HCLTech services ×2, Infosys tax rate).
