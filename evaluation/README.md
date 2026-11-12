# DHV evaluation set

This directory contains the fixed offline evaluation contract for TASK N.

- `dev.jsonl`: 16 cases used for development/regression checks.
- `holdout.jsonl`: 4 cases reserved for final reporting. It is never used to tune
  routing, retrieval, prompts, or thresholds.

The split is a deterministic 80/20 split by file membership, with disjoint case
IDs. Retrieval gold is expressed as official corpus categories plus required
evidence phrases (or explicit chunk IDs when a future benchmark needs that
granularity). Answer gold checks only the declared contract: expected status,
required markers, and forbidden claims. The CLI reports faithfulness as a
status/forbidden-claim proxy; direct calls to `score_answer_case` can also use
the output validator when evidence is supplied. It does not treat lexical
similarity as factual correctness.

`review_200/` holds a second, topic-labelled set of 200 cases (160 dev / 40 holdout)
built by `scripts/build_review_200.py` from the verified records: majors 40, tuition 40,
application thresholds 40, enrollment 30, admission scores 30, multi-turn 20. Run it with
`--dataset-dir evaluation/review_200`.

Run the offline report from the repository root:

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_evaluation --split all
```

The dataset contains no reference images, source cards, URLs, personal data, or
unverified facts. Its factual phrases are derived from the verified DHV 2026
corpus already used by the project.
