from __future__ import annotations

import unicodedata
import re
from datetime import datetime
from typing import Any


def normalize_source_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s+[a-z]+\s+\d{4}|[a-z]+\s+\d{1,2},?\s+\d{4})\b", re.I)
_GROUPED_NUMBER = re.compile(r"(?<![\w,])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w,])")


def normalize_evidence_value(value: str) -> str:
    """Normalize explicit formatting only. Never use this to verify a quote."""
    text = normalize_source_text(value)

    def date_value(match: re.Match) -> str:
        raw = match.group()
        for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y",
                    "%B %d %Y", "%b %d, %Y", "%b %d %Y"):
            try:
                return datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                pass
        return raw

    text = _DATE.sub(date_value, text)
    return _GROUPED_NUMBER.sub(lambda m: m.group().replace(",", ""), text)


def _contains_field(value: str, evidence: str) -> bool:
    value = normalize_evidence_value(value)
    evidence = normalize_evidence_value(evidence)
    return bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", evidence))


_INTERPRETATION_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "clause", "each",
    "for", "from", "has", "have", "in", "is", "item", "must", "of", "on", "or",
    "page", "per", "row", "section", "shall", "table", "that", "the", "this",
    "to", "with", "within",
}


_PLACEHOLDER_CLAUSE_REFERENCES = {
    "n/a", "n.a.", "na", "none", "null", "nil", "not applicable", "not available",
    "not stated", "not specified", "-", "–", "—",
}


def _interpretation_tokens(value: str) -> set[str]:
    text = normalize_evidence_value(value).replace("%", " percent ")
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    tokens = set()
    for token in re.findall(r"[a-z0-9]+", text):
        if token in _INTERPRETATION_STOPWORDS:
            continue
        for suffix in ("ations", "ation", "ments", "ment", "ings", "ing", "ed", "es", "s"):
            if len(token) > len(suffix) + 3 and token.endswith(suffix):
                token = token[: -len(suffix)]
                break
        token = {"percentage": "percent", "max": "maximum"}.get(token, token)
        tokens.add(token)
    return tokens


def _interpretation_supported(value: str, evidence: str) -> bool:
    tokens = _interpretation_tokens(value)
    return bool(tokens) and tokens <= _interpretation_tokens(evidence)


def page_source_text(page: dict[str, Any]) -> str:
    parts = [
        str(page.get("text_layer") or ""),
        str(page.get("transcription") or ""),
        str(page.get("supplemental_transcription") or ""),
    ]
    for table in page.get("tables") or []:
        if isinstance(table, dict):
            parts.append(str(table.get("source_text") or ""))
            parts.extend(str(cell) for row in table.get("rows") or [] for cell in row)
            parts.extend(str(cell) for cell in table.get("headers") or [])
    for form in page.get("forms_and_annexures") or []:
        parts.append(str(form))
    for clause in page.get("clauses") or []:
        if isinstance(clause, dict):
            parts.append(str(clause.get("text") or ""))
            parts.append(str(clause.get("heading") or ""))
            parts.append(str(clause.get("clause_reference") or ""))
    return "\n".join(parts)


def validate_item(
    item: dict[str, Any],
    page_records: dict[int, dict[str, Any]],
) -> list[str]:
    issues: list[str] = []
    spans = item.get("source_spans") or []
    if not spans:
        return ["No source quotation was supplied."]

    evidence_texts: list[str] = []
    for span in spans:
        page_number = span.get("page_number")
        if not isinstance(page_number, int) or page_number not in page_records:
            issues.append(f"Source page {page_number!r} is outside the tender page inventory.")
            continue
        quote = str(span.get("quote") or "")
        if not quote.strip():
            issues.append(f"Page {page_number}: the source quotation is empty.")
            continue
        source = page_source_text(page_records[page_number])
        normalized_source = normalize_source_text(source)
        normalized_quote = normalize_source_text(quote)
        if normalized_quote not in normalized_source:
            span["verification_status"] = "source_mismatch"
            issues.append(
                f"Page {page_number}: the quotation could not be matched to extracted source text; verify against the page image."
            )
        else:
            evidence_texts.append(normalized_quote)
            page_record = page_records[page_number]
            text_layer = normalize_source_text(str(page_record.get("text_layer") or ""))
            has_digital_text = page_record.get(
                "text_layer_present", len(text_layer) >= 30
            )
            if has_digital_text and normalized_quote in text_layer:
                span["verification_status"] = "mechanically_verified"
            else:
                span["verification_status"] = "visual_source_verification_required"
        clause_reference = span.get("clause_reference")
        if clause_reference:
            reference = str(clause_reference)
            if (
                normalize_source_text(reference) not in _PLACEHOLDER_CLAUSE_REFERENCES
                and normalize_source_text(reference) not in normalized_source
                and not (
                    re.search(r"[a-zA-Z]{3,}", reference)
                    and _interpretation_supported(reference, source)
                )
            ):
                issues.append(
                    f"Page {page_number}: clause reference {clause_reference!r} was not found in the extracted page content."
                )

    evidence = " ".join(evidence_texts)
    for field in ("threshold", "threshold_unit", "deadline"):
        value = item.get(field)
        if value and not _interpretation_supported(str(value), evidence):
            issues.append(
                f"{field.replace('_', ' ').capitalize()} {value!r} is not present in the supporting quotation."
            )
    return issues


def compare_independent_results(
    primary: list[dict[str, Any]], independent: list[dict[str, Any]], item_kind: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """Correlate exact repeated model observations without discarding distinct obligations."""
    def signature(item: dict[str, Any]) -> tuple[Any, ...]:
        spans = tuple(
            sorted(
                (
                    span.get("page_number"),
                    span.get("source_kind"),
                    normalize_source_text(str(span.get("clause_reference") or "")),
                    normalize_source_text(str(span.get("locator") or "")),
                    normalize_source_text(str(span.get("quote") or "")),
                )
                for span in item.get("source_spans") or []
            )
        )
        text = item.get("obligation") or item.get("criterion") or item.get("title") or ""
        return (
            spans,
            str(item.get("category") or ""),
            normalize_source_text(str(text)),
            normalize_source_text(str(item.get("mandatory_status") or "")),
            normalize_source_text(str(item.get("threshold") or "")),
            normalize_source_text(str(item.get("threshold_unit") or "")),
            normalize_source_text(str(item.get("deadline") or "")),
            normalize_source_text(
                str(
                    item.get("condition_or_exception")
                    or item.get("conditions_or_exceptions")
                    or ""
                )
            ),
            tuple(
                sorted(
                    normalize_source_text(str(value))
                    for value in item.get("evidence_requested") or []
                )
            ),
        )

    primary_by_signature: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for item in primary:
        primary_by_signature.setdefault(signature(item), []).append(item)

    issues: list[str] = []
    additions: list[dict[str, Any]] = []
    matched_primary: set[str] = set()
    for item in independent:
        matches = primary_by_signature.get(signature(item), [])
        if matches:
            matches[0]["independently_confirmed"] = True
            matches[0].setdefault("independent_ids", []).append(item["id"])
            matched_primary.add(matches[0]["id"])
            continue
        item["origin"] = "independent_review"
        item["reconciliation_notes"] = list(item.get("reconciliation_notes") or [])
        item["reconciliation_notes"].append(
            "The independent review found this item, but the primary extraction did not match it exactly."
        )
        additions.append(item)
        issues.append(
            f"Independent review added a distinct {item_kind} on page "
            f"{(item.get('source_spans') or [{}])[0].get('page_number', '?')}."
        )

    for item in primary:
        if item["id"] not in matched_primary:
            item["independent_review_status"] = "not_matched"
            issues.append(
                f"Primary {item_kind} {item['id']} was not independently matched; review its classification and evidence."
            )
        else:
            item["independent_review_status"] = "confirmed"
    return additions, issues


def validate_relationships(
    relationships: list[dict[str, Any]], valid_ids: set[str]
) -> list[str]:
    issues: list[str] = []
    for relationship in relationships:
        source_id = relationship.get("source_id")
        target_id = relationship.get("target_id")
        if source_id not in valid_ids or target_id not in valid_ids:
            issues.append(
                f"A relationship references an unknown item ({source_id!r}, {target_id!r})."
            )
    return issues
