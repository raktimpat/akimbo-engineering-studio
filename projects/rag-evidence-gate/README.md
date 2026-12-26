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
- PR CI runs the local reproducible test and release-smoke commands with read-only repository permissions. No model, paid service, API key or production deployment is required to test the tool.
- Under Studio policy, only the authorized Project Lead may manually merge a PR after independent QA, review of the exact head SHA, and successful required CI. No direct default-branch pushes or auto-merges. No release is created on PR events.


## Release and run the packaged CLI

Build a versioned, dependency-free Python zipapp in a new directory:

```sh
python release.py build --directory /tmp/rag-evidence-gate-build
python release.py verify --directory /tmp/rag-evidence-gate-build
python /tmp/rag-evidence-gate-build/rag-evidence-gate-0.1.0.pyz --version
python /tmp/rag-evidence-gate-build/rag-evidence-gate-0.1.0.pyz examples/pass.json
```

Each archive contains only the CLI, version and entry point. Entries have fixed
timestamps, permissions and ordering and use uncompressed ZIP storage for
byte-for-byte reproducibility from the same source. The matching SHA-256
sidecar is generated locally. Verification compares both files with the
canonical source-derived archive before executing isolated smoke tests for
`--version`, `--help`, PASS, FAIL and INVALID.

The release workflow tests pull requests and pushes to `main`. Only a tested
commit on `main` can create a versioned GitHub Release (for example,
`rag-evidence-gate-v0.1.0`), and the release job is the only job granted
`contents: write`. It creates a tag pointing at the tested commit, uploads
a draft release, downloads and verifies the draft assets, then publishes the
release and downloads/verifies the public assets again. It never writes to
`main`, overwrites a tag or asset, or merges a pull request. The workflow
trusts commits reaching the default branch; repository branch protection
and the studio’s merge policy must enforce the reviewed-PR requirement.

To install a release, download the `.pyz` **and** its corresponding `.sha256`
from that version's GitHub Releases page. Verify the digest before execution:

```sh
sha256sum -c rag-evidence-gate-0.1.0.pyz.sha256
python rag-evidence-gate-0.1.0.pyz --version
python rag-evidence-gate-0.1.0.pyz your-input.json
```

On platforms without `sha256sum`, calculate SHA-256 with Python's standard
library and compare it with the sidecar. The checksum detects corruption; it
is not a cryptographic signature. For provenance, check out the published
tag and run `python release.py verify --directory <download-directory>` in
this project to compare the assets against exactly that source before running.

For changes intended for release, bump `VERSION` through a new PR. A duplicate
tag or asset fails closed. A failed attempt may leave a tag or draft release;
inspect it manually before any remediation, never delete or overwrite an
existing release automatically. If a published artifact has a defect, issue
a new version through a reviewed PR; consumers can keep the previous known
good version.

The example corpus is synthetic. It contains no proprietary or user data.
