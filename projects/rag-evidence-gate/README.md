# RAG Evidence Gate

A zero-dependency Python citation-provenance gate for structured RAG responses. It rejects missing or fabricated citations before downstream automation consumes the answer. Unlike model-based factuality scores, the result is deterministic for a given input.

**This is not a fact-checker.** An exact quote may still be unrelated to a claim, incomplete, outdated, or misleading. A PASS indicates citation integrity only, not semantic entailment, relevance, truth or retrieval quality. Use a separate semantic evaluator or human review for those concerns.

## Run

Python 3.10 or later (standard library only), from this directory:

```sh
python gate.py examples/pass.json
python gate.py examples/fail.json
python gate.py - < examples/pass.json
python -m unittest discover -s tests -v
```

The CLI emits one JSON report. Exit codes:

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | PASS | Every claim has at least one citation and every cited quote passes. |
| 1 | FAIL | At least one claim has missing or invalid citation evidence. |
| 2 | INVALID | Input could not be safely read or violates the input contract. |

## Input

Supply a UTF-8 JSON document of at most 1 MiB with exactly these root fields:

```json
{
  "sources": [
    {"id": "manual", "text": "Requests time out after 30 seconds."}
  ],
  "claims": [
    {
      "id": "c1",
      "text": "The request timeout is 30 seconds.",
      "citations": [{"source_id": "manual", "quote": "time out after 30 seconds"}]
    }
  ]
}
```

Every source and claim must have a unique, nonblank string ID and nonblank text. Citation objects contain only a source ID and quote. Empty citation lists fail the evidence gate; invalid shape, empty strings, and duplicate IDs/identical citation pairs invalidate the input. Duplicate JSON keys are rejected. Unknown source IDs and unmatched or short quotes fail.

Quotes are compared as case-sensitive contiguous substrings after Unicode NFC normalization and collapsing runs of whitespace. No fuzzy matching, stemming, or model calls. A quote must have at least 12 characters after normalization; this is a conservative fixed heuristic, not a confidence score. Legitimate shorter excerpts can fail. Use sufficiently specific evidence.

## Output and integration

The JSON report includes an overall status, counts of claims/citations and valid items, per-claim results, structured validation errors and the limitation statement. It does not echo corpus, claim or quote text. Identifiers remain visible: use non-sensitive opaque IDs. No external requests are made.

The reusable `evaluate(payload)` function returns the same report structure for already-parsed data. To enforce transport size and strict JSON parsing, use the CLI boundary or enforce equivalent constraints in your calling service. Fail closed on non-PASS results and route those records to review.

## Design and operational notes

- The source corpus is a trust boundary; the gate only establishes that an excerpt exists in the supplied version of a source. Record or validate source provenance separately.
- Insert the gate after structured response generation and before a downstream action or answer publication.
- Retain reason codes and aggregate counts; avoid logging raw input.
- The PR CI runs the local reproducible test commands using read-only repository permissions. No model, paid service, API key or production deployment is required to test the tool.
- Releasing or deploying is controlled by the repository owner through a reviewed pull request.

The example corpus is synthetic. It contains no proprietary or user data.
