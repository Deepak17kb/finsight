# Hand-check of the synthetic embedder/reranker training pairs (2026-12-07)

The pairs come from `data/labels/embed_pairs.jsonl`: 1,000 questions written by qwen3:4b, one per passage.
Claude (AI) read a random sample of 20 (`random.Random(7).sample(pairs, 20)`) against the passage each was
written from. This is a quality check of training data, not eval data.

| Verdict | Count | Sample numbers and notes |
|---|---|---|
| Good: the passage answers the question as asked | 13 | 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 17, 19 |
| Usable but weak | 2 | 1 is a meta question ("the company and fiscal period … in the passage"); 15 is vague |
| Flawed premise | 5 | 8, 14 and 20 read the subsidiary table's "% of consolidated net assets / profit" columns as revenue share. 16 asks for specific award names the passage does not give. 18 misreads quick commerce as Paytm's own platform. |

- All 20 questions are about their own passage, so the retrieval label ("this chunk") is right for every one.
- Only 15 of 20 are answerable from the passage as worded.
- 13 of 20 are clean.
- One wording slip was noted: "fiscal 2 024" (sample 12).
- **Implication:** the pairs teach the model which passage matches a question well enough. They also carry the generator's habits (long "according to the FYxxxx annual report" phrasing, misread tables). The development set comes from the same generator, so dev-set gains overstate gains on human questions. The held-out `questions_new.csv` result is the one to trust (see README, Phase 3).
