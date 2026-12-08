# Q&A evasiveness — hand check (2026-12-08)

Checked by Claude (AI) by reading each question/answer pair in full. There are no human labels, so these are
precision estimates on small samples; recall is unknown. Pairs: 693 analyst question → management answer pairs
from the 30 transcripts (5 companies). Results files: `2026-12-08_evasiveness_v1.json`, `2026-12-08_evasiveness_v2.json`.

"Evasive" here means the reply does not give the information asked for: declines, deflects, or answers a different
question. A short "Yes, that's correct." to a yes/no question is an answer.

## Round 1 — rules v1 (27 flagged "possibly evasive"; seeded sample of 15, `random_state=0`)

| # | Pair (symbol, quarter, answer page) | Reply (short) | Verdict |
|---|---|---|---|
| 1 | HCLTECH FY26 Q3 p18 | "Yes. Yes." | answered (closed question) |
| 2 | TCS FY26 Q2 p23 | "Yes." | answered |
| 3 | PAYTM FY26 Q3 p11 | "It's two days away. So let's just wait now." | **evasive** (deferred) |
| 4 | PAYTM FY26 Q4 p3 | "I think, no impact. We did a press release…" | answered |
| 5 | INFY FY26 Q3 p10 | "we do not provide deal by deal revenue estimates" | **evasive** (declined) |
| 6 | PAYTM FY26 Q2 p4 | "No, I meant on payment processing margin…" | answered (clarification) |
| 7 | PERSISTENT FY27 Q2 p23 | "No." | answered |
| 8 | PAYTM FY26 Q2 p20 | "That is the question. Perfectly said, yes." | answered |
| 9 | PAYTM FY26 Q4 p10 | "Can you just go to the first question again?" | not an answer (asks to repeat) |
| 10 | PERSISTENT FY26 Q1 p22 | "That's right." | answered |
| 11 | PAYTM FY26 Q4 p3 | "No comments towards any guidance or hint of it." | **evasive** (declined) |
| 12 | HCLTECH FY26 Q2 p20 | "Yes, I would agree with you." | answered |
| 13 | PAYTM FY26 Q1 p7 | "I wouldn't… Sorry, please finish." | not an answer (interruption) |
| 14 | TCS FY26 Q4 p25-26 | "Yes, that's correct." | answered |
| 15 | TCS FY26 Q4 p23 | "if you look at Q4, we have not called out any one-offs, so it is business as usual" | answered indirectly (borderline) |

**Precision v1: 3/15 = 0.20.** Cause: the cross-encoder gives near-zero relevance to short confirmations, which
share no words with the question, so "low relevance + short" mostly caught direct yes/no answers.

## Rules v2 (changed because of round 1)

- A short reply that opens with a direct yes/no/confirmation ("Yes", "No", "That's right", "I agree", "no impact",
  optionally after "I think"/"so"/"well") is not flagged for shortness.
- Requests to repeat and interruptions ("go to the first question again", "please finish") are not flagged.
- Added "no comment(s)" and "not going to comment/give/share" to the decline list, and "let's (just) wait" to the
  deflection list.
- Fixed a bug found while re-running: a missing deflection phrase is NaN in pandas, which is truthy; the first v2
  run flagged 68 pairs because of it.

v2 flags 11 pairs (HCLTECH 1, INFY 4, PAYTM 3, PERSISTENT 2, TCS 1) and 21 explicit declines.

## Round 2 — the 7 v2 flags NOT seen in round 1 (the fair estimate)

| # | Pair | Reply (short) | Verdict |
|---|---|---|---|
| 1 | HCLTECH FY26 Q1 p24 | "Sorry, we didn't understand the question. There was some noise on the line." | not an answer (line noise) — miss of the v2 interruption list |
| 2 | INFY FY26 Q4 p9-10 | "These are things which are always more difficult to estimate… the situation in the Middle East may find… resolution… AI traction…" | answered (hedged, but lists the conditions asked for) |
| 3 | INFY FY27 Q1 p19 | "it is something we look at internally, but it is not something we share externally" | **evasive** (declined) |
| 4 | INFY FY27 Q2 p14 | "it is very difficult to call out each factor… lower end is deterioration and upper end would be improvement" | **evasive** (pricing assumption not answered) |
| 5 | PAYTM FY26 Q2 p12 | "We haven't shared that number. We believe at this point it's commercially sensitive" | **evasive** (declined) |
| 6 | PERSISTENT FY26 Q2 p16 | "It all depends upon how some of the deals get structured… The current range… will continue in the next few quarters" | answered (hedged) |
| 7 | PERSISTENT FY26 Q4 p24 | "I don't want to give you forward-looking guidance. All I can say is…" | **evasive** (declined) |

**Precision v2 on unseen pairs: 4/7 ≈ 0.57** (very small sample; a 95% Wilson interval is roughly 0.25–0.84).
Of the 4 v2 flags that were also in round 1, 2 are evasive (#3, #5 above) and 2 are not (#8, #15), so all 11 v2
flags: 6/11 evasive.

## Explicit declines ("declined", v1 list of 19, read in context)

15 of the 16 whose decline phrase is inside the stored 800-character excerpt are real non-disclosures (mostly
"we don't give forward-looking guidance", "we don't disclose the margins separately", "we do not share the ACV
numbers"). One is a false hit: HCLTECH FY26 Q3 p16, "We can't give such a precise range", which explains the 0.5%
guidance range it does give. Several Persistent declines are followed by an "aspirational" number, so a decline is
often a partial answer, not a refusal.

## Known misses, not fixed (fixing them on the checked pairs would be tuning on the check)

- "didn't understand the question" / "noise on the line" is not in the interruption list.
- Hedged-but-substantive answers ("difficult to estimate… however…") still trip the deflection list.
- Recall is unmeasured: a long answer that talks around the question with on-topic words gets high relevance and
  is never flagged.
