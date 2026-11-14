# DHV evaluation set

This directory contains the fixed offline evaluation contract for TASK N.

The original 20-case set below is a small legacy smoke suite, not the full
acceptance benchmark. Use `review_200/` for the requested six-topic review.

- `dev.jsonl`: 16 cases used for development/regression checks.
- `holdout.jsonl`: 4 legacy reporting cases.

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
`--dataset-dir evaluation/review_200` (the CLI default). Pass `--dataset-dir evaluation`
to run the legacy smoke suite explicitly.

Each answer is tied to source PDF fingerprints. Score retrieval must match the
fact type (application threshold, admission score or supplementary threshold),
method, and named major where applicable. There are 195 retrieval cases and 5
unknown-major boundary cases. All 20 dialogue cases execute their setup turns
through ChatService, then pass the returned state and actual assistant history
to the final turn. A failed setup fails the case. Dialogue families stay within
one split. Exceptions remain failures in metric denominators.

```powershell
python -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --split dev --strict --output reports/review_200_dev.json
python -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --split holdout --output reports/review_200_holdout.json
python -m evaluation.run_evaluation --backend chroma --strict --output reports/review_200_chroma.json
python -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --backend live --output reports/review_200_live.json
```

`offline` uses lexical retrieval and an evidence-only generation double.
`chroma` uses the actual configured vector index and the same generation double,
so indexing/retrieval can be checked without running Ollama. `live`
uses configured ChromaDB embeddings and Ollama. Reports record exact dataset
hashes, model names, library versions, answers, setup checks and per-topic
metrics. `--strict` exits nonzero on any answer/intent failure or runtime error.
These fixed splits are regression checks; after inspection they are not an
unseen, independent benchmark. Required/forbidden phrase matching is an automated
contract, not a claim that every possible factual statement is correct. The
reported faithfulness field without explicit evidence is only a proxy.

Run the offline report from the repository root:

```powershell
.\.venv\Scripts\python.exe -m evaluation.run_evaluation --split all
```

The dataset contains no personal data. Provenance includes official source URLs
and SHA-256 fingerprints of the supplied PDFs. Its factual phrases come from
the reviewed DHV 2026 corpus already used by the project.
