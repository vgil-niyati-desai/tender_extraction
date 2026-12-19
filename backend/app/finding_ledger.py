"""Job-local source inventory and durable, independently stored finding records.

The source inventory is written once. Model observations and finding revisions are
stored separately so neither can change the original PDF inventory.
"""
from __future__ import annotations

import hashlib
import json
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import pymupdf

from .storage import read_json, utc_now, write_json_atomic
from .validation import normalize_source_text

active_ledger: ContextVar[FindingLedger | None] = ContextVar("active_finding_ledger", default=None)
raw_response_recorder: ContextVar[Any] = ContextVar("raw_response_recorder", default=None)


def digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def create_source_inventory(document: pymupdf.Document, data: bytes, directory: Path) -> dict:
    """Inventory original PDF content once, independently of model readings."""
    document_id = hashlib.sha256(data).hexdigest()
    target = directory / "source-inventory.json"
    if target.exists():
        inventory = read_json(target)
        if inventory["document_id"] != document_id:
            raise ValueError("The stored source inventory belongs to a different PDF.")
        return inventory
    pages = []
    for index in range(document.page_count):
        page = document.load_page(index)
        number = index + 1
        label = page.get_label() or None
        page_id = f"{document_id}:p{number}"
        segments = []
        for block_index, block in enumerate(page.get_text("blocks", sort=True)):
            # PyMuPDF block type 0 is text. Images remain addressable via the page.
            if len(block) < 7 or block[6] != 0 or not str(block[4]).strip():
                continue
            segments.append({
                "segment_id": f"{page_id}:text{block_index}",
                "document_id": document_id, "page_id": page_id,
                "pdf_page_number": number, "printed_page_label": label,
                "source_type": "pdf_text", "original_text": str(block[4]),
                "region": list(block[:4]), "extraction_method": "pymupdf_text_blocks",
                "readability": "extracted_unverified",
            })
        segments.append({
            "segment_id": f"{page_id}:visual", "document_id": document_id,
            "page_id": page_id, "pdf_page_number": number,
            "printed_page_label": label, "source_type": "visual",
            "original_text": "", "region": list(page.rect),
            "extraction_method": "original_pdf_page", "readability": "not_assessed",
        })
        pages.append({"page_id": page_id, "pdf_page_number": number,
                      "printed_page_label": label, "segments": segments})
    inventory = {"version": 1, "document_id": document_id, "pages": pages}
    write_json_atomic(target, inventory)
    return inventory


class FindingLedger:
    def __init__(self, directory: Path, inventory: dict):
        self.job_directory = directory
        self.directory = directory / "finding-ledger"
        self.inventory = inventory
        self.pages = {p["pdf_page_number"]: p for p in inventory["pages"]}

    def store_reading(self, role: str, reading: dict) -> None:
        page = self.pages[reading["page_number"]]
        layers = []
        for field, source_type in (("transcription", "transcription"),
                                   ("supplemental_transcription", "transcription"),
                                   ("tables", "table"), ("clauses", "clause"),
                                   ("forms_and_annexures", "form")):
            content = reading.get(field)
            if content:
                layers.append({"segment_id": digest([page["page_id"], role, field, content]),
                    "document_id": self.inventory["document_id"], "page_id": page["page_id"],
                    "pdf_page_number": page["pdf_page_number"],
                    "printed_page_label": reading.get("printed_page_label") or page["printed_page_label"],
                    "source_type": source_type, "original_extracted_text": content,
                    "region_reference": page["page_id"] + ":visual",
                    "extraction_method": role, "readability": reading.get("state", "unreadable")})
        layer = {"role": role, "page_id": page["page_id"], "reading": reading, "segments": layers}
        path = self.job_directory / "source-layers" / role / str(page["pdf_page_number"]) / f"{digest(layer)}.json"
        if not path.exists():
            write_json_atomic(path, layer)

    def path(self, finding_id: str) -> Path:
        return self.directory / "findings" / f"{finding_id}.json"

    def get(self, finding_id: str) -> dict | None:
        if not re.fullmatch(r"[RQ][PA][0-9a-f]{32}", finding_id):
            return None
        path = self.path(finding_id)
        return read_json(path) if path.is_file() else None

    def reconciled_record(self, finding_id: str) -> dict:
        record = self.get(finding_id)
        if not record or "current_record" not in record:
            raise ValueError(f"Reconciled finding {finding_id} is missing from the ledger.")
        return record["current_record"]

    def observation_id(self, kind: str, origin: str, observation: dict) -> str:
        # Model-local IDs and chunk boundaries can change during recovery.
        content = {k: v for k, v in observation.items() if k != "local_id"}
        prefix = ("R" if kind == "requirement" else "Q") + ("A" if origin == "independent_review" else "P")
        return prefix + digest([self.inventory["document_id"], origin, kind, content])[:32]

    def capture_raw(self, response: dict, origin: str, pages: list[dict], unit: str) -> None:
        """Keep the response before schema validation, including malformed candidates."""
        from .models import Requirement, QualificationCriterion
        from types import SimpleNamespace

        self.checkpoint(unit, "raw_response", {"response": response})
        groups = (
            ("requirement", "requirements", "independently_found_requirements", Requirement),
            ("qualification", "qualification_criteria", "independently_found_qualification_criteria",
             QualificationCriterion),
        )
        for kind, key, independent_key, model in groups:
            candidates = response.get(key) or response.get(independent_key) or []
            if not isinstance(candidates, list):
                continue
            for index, candidate in enumerate(candidates):
                try:
                    item = model.model_validate(candidate)
                except ValueError as error:
                    raw = candidate if isinstance(candidate, dict) else {"raw_value": candidate}
                    fid = self.observation_id(kind, origin, raw)
                    if self.get(fid) is None:
                        record = {"finding_id": fid, "finding_type": kind, "origin": origin,
                            "document_id": self.inventory["document_id"], "original_observation": raw,
                            "source_span_refs": [], "source_segment_refs": [
                                {"pdf_page_number": p.get("page_number")} for p in pages],
                            "normalized_fields": {}, "evidence_status": "unverified",
                            "independent_review_status": "pending", "reconciliation_status": "unresolved",
                            "related_finding_ids": [], "revision": 1,
                            "validation_issues": [f"Model schema: {error}"],
                            "history": [{"stage": "schema_rejected", "unit_id": unit, "ordinal": index}],
                            "observations": [{"unit_id": unit, "ordinal": index, "observation": raw}]}
                        write_json_atomic(self.path(fid), record)
                    continue
                result = SimpleNamespace(**{key: [item]})
                self.capture(result, origin, pages, f"{unit}:{kind}:{index}")

    def capture(self, result: Any, origin: str, pages: list[dict], unit_id: str) -> None:
        """Persist every typed model candidate before any semantic checks."""
        groups = (
            ("requirement", getattr(result, "requirements", None) or
             getattr(result, "independently_found_requirements", [])),
            ("qualification", getattr(result, "qualification_criteria", None) or
             getattr(result, "independently_found_qualification_criteria", [])),
        )
        for kind, items in groups:
            for ordinal, item in enumerate(items):
                observation = item.model_dump(mode="json")
                fid = self.observation_id(kind, origin, observation)
                record = self.get(fid)
                refs = []
                for span in observation.get("source_spans", []):
                    page = self.pages.get(span.get("page_number"))
                    refs.append({"span_id": digest([self.inventory["document_id"], span])[:32],
                                 "page_id": page["page_id"] if page else None,
                                 "pdf_page_number": span.get("page_number"),
                                 "quote": span.get("quote"), "locator": span.get("locator")})
                source_refs = []
                for source in pages:
                    page = self.pages.get(source.get("page_number"))
                    if page:
                        source_refs.append({"page_id": page["page_id"],
                                            "segment_ids": [s["segment_id"] for s in page["segments"]],
                                            "excerpt_start": source.get("source_start"),
                                            "excerpt_end": source.get("source_end")})
                if record is None:
                    record = {"finding_id": fid, "finding_type": kind, "origin": origin,
                              "document_id": self.inventory["document_id"],
                              "original_observation": observation, "source_span_refs": refs,
                              "source_segment_refs": [], "normalized_fields": {},
                              "evidence_status": "unverified", "independent_review_status": "pending",
                              "reconciliation_status": "pending", "related_finding_ids": [],
                              "revision": 1, "validation_issues": [], "history": [],
                              "observations": []}
                event = {"stage": "captured", "unit_id": str(unit_id), "source_refs": source_refs,
                         "local_id": observation.get("local_id"), "ordinal": ordinal}
                if event not in record["history"]:
                    record["source_segment_refs"] = list(record["source_segment_refs"])
                    for ref in source_refs:
                        if ref not in record["source_segment_refs"]:
                            record["source_segment_refs"].append(ref)
                    record["history"].append(event)
                    record.setdefault("observations", []).append({
                        "unit_id": str(unit_id), "ordinal": ordinal, "observation": observation})
                    write_json_atomic(self.path(fid), record)
                # Resolve exact local text anchors after saving the observation.
                saved = self.get(fid)
                anchored = []
                for ref in saved["source_span_refs"]:
                    page = self.pages.get(ref["pdf_page_number"])
                    quote = normalize_source_text(ref["quote"])
                    matches = [s["segment_id"] for s in page["segments"]
                               if s["source_type"] == "pdf_text" and quote
                               and quote in normalize_source_text(s["original_text"])] if page else []
                    anchored.append({**ref, "segment_ids": matches,
                        "visual_page_ref": next((s["segment_id"] for s in page["segments"]
                            if s["source_type"] == "visual"), None) if page else None})
                if anchored != saved["source_span_refs"]:
                    self.update(fid, "source_anchors", {"source_span_refs": anchored})
                # Scope checks happen only after the original observation is durable.
                excerpts = {p["page_number"]: p["source_excerpt"] for p in pages
                            if "source_excerpt" in p}
                supplied_pages = {p["page_number"] for p in pages}
                scope_issues = [
                    f"Page {s['page_number']}: source page is outside the supplied segment."
                    for s in observation.get("source_spans", []) if s["page_number"] not in supplied_pages
                ] + [
                    f"Page {s['page_number']}: quotation is outside the supplied source segment."
                    for s in observation.get("source_spans", [])
                    if s["page_number"] in excerpts and normalize_source_text(s["quote"])
                    not in normalize_source_text(excerpts[s["page_number"]])
                ]
                if scope_issues:
                    self.update(fid, "segment_scope", {"scope_issues": scope_issues,
                                "evidence_status": "rejected", "validation_issues": scope_issues})
                elif self.get(fid).get("scope_issues"):
                    self.update(fid, "segment_scope_resolved", {"scope_issues": [],
                                "evidence_status": "unverified", "validation_issues": []})
        self.checkpoint(str(unit_id), "captured", {"origin": origin,
            "finding_ids": [self.observation_id(kind, origin, item.model_dump(mode="json"))
                            for kind, items in groups for item in items]})

    def update(self, fid: str, stage: str, changes: dict, details: dict | None = None) -> None:
        record = self.get(fid)
        if record is None:
            raise ValueError(f"Finding {fid} was not captured before {stage}.")
        event = {"stage": stage, "changes": changes, "details": details or {}}
        if (all(record.get(k) == v for k, v in changes.items())
                and any(all(entry.get(k) == v for k, v in event.items()) for entry in record["history"])):
            return
        record.update(changes)
        record["revision"] += 1
        record["history"].append({**event, "at": utc_now()})
        write_json_atomic(self.path(fid), record)

    def checkpoint(self, unit: str, state: str, details: dict) -> None:
        # Each transition has its own content-addressed file, preserving failures.
        event = {"unit_id": unit, "state": state, "details": details}
        path = self.directory / "checkpoints" / f"{digest(event)}.json"
        if not path.exists():
            write_json_atomic(path, {**event, "recorded_at": utc_now()})
