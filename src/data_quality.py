"""Lossless Q&A normalization and provenance checks, independent of chatbot predictions.

Original workbook cells remain the audit source. Normalized text is a separate
view; formatting cleanup must never silently turn an unverified answer into gold.
This module uses only the standard library so dataset audit works before models
or the application dependencies have been installed.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA_VERSION = 1
RAW_FIELDS = ("tt", "question", "reference_answer", "source")


def normalize_text(value: object, *, multiline: bool = False) -> str:
    text = unicodedata.normalize("NFC", str(value or ""))
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    text = text.replace("\ufeff", "").replace("\u200b", "")
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n")]
    if multiline:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return " ".join(" ".join(lines).split())


def question_key(value: object) -> str:
    # Keep Vietnamese accents: stripping them would merge distinct questions.
    return " ".join(re.sub(r"[^\w\s]", " ", normalize_text(value).casefold()).split())


def row_fingerprint(row: dict[str, object]) -> str:
    cells = tuple(str(row.get(field) or "") for field in RAW_FIELDS)
    return hashlib.sha256(json.dumps(cells, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def source_review(value: object, *, corpus_urls: set[str] | None = None) -> dict[str, object]:
    text = normalize_text(value)
    urls = re.findall(r"https?://[^\s<>]+", text)
    official = []
    for url in urls:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme == "https" and not parsed.username and not parsed.password and (host == "dhv.edu.vn" or host.endswith(".dhv.edu.vn")):
            official.append(url)
    if text.casefold() == "tự làm":
        kind = "self_authored"
    elif urls and len(official) == len(urls):
        kind = "official_url"
    elif urls:
        kind = "unverified_url"
    elif re.search(r"\.(pdf|docx?|xlsx?)$", text, re.IGNORECASE):
        kind = "unresolved_local_document"
    else:
        kind = "unverified_source"
    covered = bool(official and corpus_urls and set(official).issubset(corpus_urls))
    return {
        "kind": kind,
        "urls": urls,
        "official_urls": official,
        "in_verified_corpus": covered,
        "answer_fact_checked": False,
        "review_required": True,
        "reason": "reference_answer_requires_fact_review" if covered else "source_not_resolved_in_verified_corpus",
    }


def normalize_row(row: dict[str, object], *, corpus_urls: set[str] | None = None) -> dict[str, object]:
    result = dict(row)
    result["normalization_version"] = SCHEMA_VERSION
    result["normalized"] = {
        "question": normalize_text(row.get("question")),
        "reference_answer": normalize_text(row.get("reference_answer"), multiline=True),
        "source": normalize_text(row.get("source")),
    }
    result["source_review"] = source_review(row.get("source"), corpus_urls=corpus_urls)
    return result


def corpus_source_urls(root: Path) -> set[str]:
    manifest = root / "data" / "raw" / "manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    return {str(url) for entry in payload["documents"] if entry.get("status") == "verified"
            for url in [entry.get("source_url"), *(entry.get("source_urls") or [])] if url}


def audit_normalized_rows(rows: list[dict[str, object]], *, expected_total: int = 500) -> dict[str, object]:
    errors = []
    ids = [row.get("id") for row in rows]
    if len(rows) != expected_total:
        errors.append(f"expected {expected_total} rows, got {len(rows)}")
    if ids != [f"UQ{n:04d}" for n in range(1, expected_total + 1)]:
        errors.append("IDs must be unique, ordered and sequential")
    keys = Counter(question_key(row.get("question")) for row in rows)
    for row in rows:
        identifier = row.get("id", "<missing>")
        if row.get("source_row_sha256") != row_fingerprint(row):
            errors.append(f"{identifier}: original workbook cells changed")
        if row.get("normalization_version") != SCHEMA_VERSION:
            errors.append(f"{identifier}: unsupported normalization schema")
        expected = normalize_row(row)["normalized"]
        if row.get("normalized") != expected:
            errors.append(f"{identifier}: stale or missing normalized text")
        if any(not str(row.get(key) or "").strip() for key in RAW_FIELDS):
            errors.append(f"{identifier}: blank required cell")
        if not isinstance(row.get("source_excel_row"), int):
            errors.append(f"{identifier}: missing workbook row provenance")
        review = row.get("source_review")
        expected_review = source_review(row.get("source"))
        if not isinstance(review, dict) or any(review.get(key) != expected_review[key]
                for key in ("kind", "urls", "official_urls", "answer_fact_checked", "review_required")):
            errors.append(f"{identifier}: incorrect source verification status")
    duplicates = {key: count for key, count in keys.items() if count > 1}
    if duplicates:
        errors.append("duplicate normalized questions")
    return {
        "schema_version": SCHEMA_VERSION, "total": len(rows), "valid": not errors, "errors": errors,
        "normalized_duplicates": duplicates,
        "source_kinds": dict(Counter(row.get("source_review", {}).get("kind", "missing") for row in rows)),
        "references_requiring_review": sum(bool(row.get("source_review", {}).get("review_required")) for row in rows),
        "policy": "format_normalization_is_not_factual_verification",
    }
