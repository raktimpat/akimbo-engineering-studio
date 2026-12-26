"""Deterministic, offline integrity checks for structured RAG citations.

This is an evidence-provenance gate, not an entailment or factuality model.
"""
from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from typing import Any, BinaryIO

MAX_INPUT_BYTES = 1024 * 1024
MIN_QUOTE_CHARS = 12
LIMITATION = (
    "PASS means citation text matches the declared source; it does not establish "
    "semantic entailment, factual accuracy, relevance, recency, or retrieval quality."
)
EXIT_CODES = {"PASS": 0, "FAIL": 1, "INVALID": 2}


def normalize(value: str) -> str:
    """NFC Unicode and whitespace collapse; case and punctuation stay unchanged."""
    return " ".join(unicodedata.normalize("NFC", value).split())


def _report(status: str, *, claims: list[dict[str, Any]] | None = None,
            errors: list[dict[str, str]] | None = None) -> dict[str, Any]:
    results = claims if claims is not None else []
    citations = [c for claim in results for c in claim["citations"]]
    return {
        "status": status,
        "claim_count": len(results),
        "valid_claims": sum(c["status"] == "PASS" for c in results),
        "citation_count": len(citations),
        "valid_citations": sum(c["status"] == "PASS" for c in citations),
        "claims": results,
        "errors": errors if errors is not None else [],
        "limitation": LIMITATION,
    }


def _invalid(path: str, reason: str) -> dict[str, Any]:
    return _report("INVALID", errors=[{"path": path, "reason": reason}])


class InvalidInput(ValueError):
    """Schema or decoding failure, never containing user-provided document text."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(reason)
        self.path = path
        self.reason = reason


def _require_object(value: Any, keys: set[str], path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidInput(path, "expected_object")
    if set(value) != keys:
        raise InvalidInput(path, "invalid_object_keys")
    return value


def _require_list(value: Any, path: str, *, nonempty: bool = False) -> list[Any]:
    if not isinstance(value, list):
        raise InvalidInput(path, "expected_array")
    if nonempty and not value:
        raise InvalidInput(path, "empty_array")
    return value


def _require_text(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise InvalidInput(path, "expected_string")
    if not normalize(value):
        raise InvalidInput(path, "empty_string")
    return value


def _validate(payload: Any) -> tuple[dict[str, str], list[tuple[str, list[tuple[str, str]]]]]:
    """Validate the complete input before assessing any citation."""
    root = _require_object(payload, {"sources", "claims"}, "$")
    source_rows = _require_list(root["sources"], "$.sources", nonempty=True)
    claim_rows = _require_list(root["claims"], "$.claims", nonempty=True)
    sources: dict[str, str] = {}
    for i, item in enumerate(source_rows):
        path = f"$.sources[{i}]"
        source = _require_object(item, {"id", "text"}, path)
        source_id = _require_text(source["id"], f"{path}.id")
        source_text = _require_text(source["text"], f"{path}.text")
        if source_id in sources:
            raise InvalidInput(f"{path}.id", "duplicate_source_id")
        sources[source_id] = normalize(source_text)

    seen_claims: set[str] = set()
    claims: list[tuple[str, list[tuple[str, str]]]] = []
    for i, item in enumerate(claim_rows):
        path = f"$.claims[{i}]"
        claim = _require_object(item, {"id", "text", "citations"}, path)
        claim_id = _require_text(claim["id"], f"{path}.id")
        _require_text(claim["text"], f"{path}.text")
        if claim_id in seen_claims:
            raise InvalidInput(f"{path}.id", "duplicate_claim_id")
        seen_claims.add(claim_id)
        raw_citations = _require_list(claim["citations"], f"{path}.citations")
        citations: list[tuple[str, str]] = []
        seen_citations: set[tuple[str, str]] = set()
        for j, item_citation in enumerate(raw_citations):
            citation_path = f"{path}.citations[{j}]"
            citation = _require_object(item_citation, {"source_id", "quote"}, citation_path)
            source_id = _require_text(citation["source_id"], f"{citation_path}.source_id")
            quote = _require_text(citation["quote"], f"{citation_path}.quote")
            pair = (source_id, quote)
            if pair in seen_citations:
                raise InvalidInput(citation_path, "duplicate_citation")
            seen_citations.add(pair)
            citations.append((source_id, normalize(quote)))
        claims.append((claim_id, citations))
    return sources, claims


def evaluate(payload: object) -> dict[str, Any]:
    """Assess citation integrity, with no partial PASS on invalid input.

    Status reasons:
        matched: normalized exact contiguous quote in the declared corpus source.
        unknown_source: source ID is absent from the corpus.
        quote_too_short: normalized quote has fewer than MIN_QUOTE_CHARS characters.
        quote_not_found: normalized exact quote not found in the declared source.
        no_citations / invalid_citations / all_citations_valid: claim-level result.

    INVALID reports contain validation reason codes and safe structural paths only.
    A claim passes only when it has at least one citation and all citations pass.
    """
    try:
        sources, claims = _validate(payload)
    except InvalidInput as error:
        return _invalid(error.path, error.reason)

    results: list[dict[str, Any]] = []
    for claim_id, citations in claims:
        citation_results: list[dict[str, str]] = []
        for source_id, quote in citations:
            if source_id not in sources:
                reason = "unknown_source"
            elif len(quote) < MIN_QUOTE_CHARS:
                reason = "quote_too_short"
            elif quote not in sources[source_id]:
                reason = "quote_not_found"
            else:
                reason = "matched"
            citation_results.append({
                "source_id": source_id,
                "status": "PASS" if reason == "matched" else "FAIL",
                "reason": reason,
            })
        if not citation_results:
            claim_reason = "no_citations"
        elif any(c["status"] != "PASS" for c in citation_results):
            claim_reason = "invalid_citations"
        else:
            claim_reason = "all_citations_valid"
        results.append({
            "claim_id": claim_id,
            "status": "PASS" if claim_reason == "all_citations_valid" else "FAIL",
            "reason": claim_reason,
            "citations": citation_results,
        })
    overall = "PASS" if all(claim["status"] == "PASS" for claim in results) else "FAIL"
    return _report(overall, claims=results)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise InvalidInput("$", "duplicate_json_key")
        obj[key] = value
    return obj


def _reject_constant(_value: str) -> Any:
    raise InvalidInput("$", "non_finite_json_number")


def _read_payload(stream: BinaryIO) -> Any:
    data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise InvalidInput("$", "input_too_large")
    try:
        decoded = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise InvalidInput("$", "invalid_utf8") from error
    try:
        return json.loads(
            decoded,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (json.JSONDecodeError, RecursionError) as error:
        raise InvalidInput("$", "invalid_json") from error
    except ValueError as error:
        if isinstance(error, InvalidInput):
            raise
        raise InvalidInput("$", "invalid_json") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="UTF-8 JSON file, or '-' to read standard input")
    args = parser.parse_args(argv)
    try:
        if args.input == "-":
            payload = _read_payload(sys.stdin.buffer)
        else:
            with open(args.input, "rb") as stream:
                payload = _read_payload(stream)
        report = evaluate(payload)
    except OSError:
        report = _invalid("$", "input_unreadable")
    except InvalidInput as error:
        report = _invalid(error.path, error.reason)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
