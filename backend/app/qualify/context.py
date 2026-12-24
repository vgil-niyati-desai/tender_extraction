"""Run context (PMS, LLM, bid date, timers) and the per-criterion evidence bag."""
from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from datetime import date
from typing import Any

from . import own_paper, same_paper, second_text
from .llm import QualifyLLM
from .pms_client import PMSError, ReadOnlyPMS, pages_of
from .quotes import verify_quote

PROOF_RANK = {  # VGIL's own proof of work, strongest first
    "Completion Certificate": 0, "Client Testimonial": 1, "Go-live Certificate": 1, "Work Order": 2, "Contract": 3,
    "Agreement": 3, "LOI": 4, "Purchase Order": 4, "Acceptance of Tender-cum-Order": 4,
    "Acceptance of Quotation-cum-Order": 4, "Addendum": 6, "CA Certificate": 2,
    # a client's paper that shows delivery, not completed work; a panel letter shows neither an order nor work
    "Installation Certificate": 3, "Empanelment Letter": 6,
}
EXCLUDED_TYPES = {"Tender Document", "Technical Proposal", "Submitted Bid", "Resume", "CV", "Resume CV",
                  "Financial Proposal", "Corrigendum", "Pre-bid Reply"}


class Ctx:
    def __init__(self, pms: ReadOnlyPMS, llm: QualifyLLM, bid_date: date | None, tender: dict[str, Any]):
        self.pms = pms
        self.llm = llm
        self.bid_date = bid_date
        self.tender = tender
        self.bid_text = str((tender or {}).get("final_submission_date") or (tender or {}).get("original_submission_date")
                            or "")
        self.stage_seconds: dict[str, float] = {}
        self._docs: dict[tuple, tuple[dict, dict[int, str]]] = {}
        self._lock = threading.Lock()
        self.id_flags: list[str] = []
        self.identity: dict[str, Any] = {}
        self._bidder: dict[str, Any] | None = None
        self._gate: dict[str, tuple[str, str]] = {}  # company paper -> whose it is and whether it is in force (own_paper.look)
        self.gate_log: dict[str, tuple[str, str, dict]] = {}  # the same for the papers the row now judged has looked at
        self._templates: dict[str, dict[str, Any]] = {}
        self.replays: dict[tuple, dict[str, Any]] = {}  # (row, check): the past-work decision on another wording (read_test.py)
        self.named_providers: list | None = None  # services._named_providers, read once per tender
        self.ambiguities: list[dict[str, Any]] = []  # what extraction noted as unclear or contradictory in the tender
        self.staff_rows: list[dict[str, Any]] = []  # the staff rows of the tender, when a run judges those
        self.rows: list[dict[str, Any]] = []  # every bid-stage row of the tender, for a row that refers to another

    def bid_date_review(self, p: dict[str, Any], use: str) -> dict[str, Any]:
        """The bid date could not be read: say so on the part that needed it (never a silent 'today')."""
        if self.bid_date is None:
            note = (f"bid date not read from '{self.bid_text or 'nothing given'}': {use}")
            p.setdefault("needs_review", [])
            if note not in p["needs_review"]:
                p["needs_review"].append(note)
        return p

    @contextmanager
    def stage(self, name: str):
        started = time.monotonic()
        try:
            yield
        finally:
            with self._lock:
                self.stage_seconds[name] = self.stage_seconds.get(name, 0.0) + time.monotonic() - started

    # ---------------------------------------------------------------- PMS reads (cached per run)

    def company_docs(self) -> list[dict[str, Any]]:
        return self.pms.get("company", full=1).get("company_documents") or []

    def company_docs_of(self, *types: str) -> list[dict[str, Any]]:
        """The bidder's own company papers of these types that are in force; what the gate (own_paper) sets aside is remembered for the row."""
        wanted = [t.lower() for t in types]
        return self.own([d for d in self.company_docs() if any(w in str(d.get("document_type") or "").lower() for w in wanted)])

    def bidder(self) -> dict[str, Any]:
        """The names (present and former), PAN and CIN of the bidder, from its GST, incorporation and PAN papers."""
        if self._bidder is None:
            found: list[str] = [str(self.identity["legal_name"])] if self.identity.get("legal_name") else []
            pan, cin, legal = self.identity.get("pan"), None, []
            for d in self.company_docs():
                kind = str(d.get("document_type") or "").lower()
                if not any(k in kind for k in ("gst registration", "incorporation", "pan card", "udyam")):
                    continue
                try:
                    pages = self.doc(d["id"])[1]
                except PMSError:  # one identity paper that cannot be read: the others name the bidder too
                    continue
                for t in pages.values():
                    if "gst" in kind and (m := re.search(r"Legal Name\s*:?\s*([A-Z][A-Za-z .&()-]+?)\s*(?:\n|$)", t)):
                        legal.append(m.group(1).strip())
                    if "incorporation" in kind and not cin and (m := own_paper.CIN.search(t)):
                        cin = m.group(0)
                    if "pan" in kind and not pan and (m := own_paper.PAN.search(t)):
                        pan = m.group(0)
                    if "gst" in kind or "incorporation" in kind:
                        found += own_paper.former_names(t)
            legal = sorted(set(legal), key=lambda n: -legal.count(n))
            self._bidder = {"names": list(dict.fromkeys(legal[:1] + found)), "pan": pan, "cin": cin}
        return self._bidder

    def own(self, docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``docs`` without another company's papers and without those that say they are cancelled or suspended."""
        kept = []
        for d in docs:
            if d["id"] not in self._gate:
                try:
                    bidder, pages = self.bidder(), self.doc(d["id"])[1]
                except PMSError:  # the check that reads the paper meets the same error and says so
                    kept.append(d)
                    continue
                self._gate[d["id"]] = own_paper.look("\n".join(pages.values()), bidder, self.bid_date) if any(pages.values()) else ("own", "")
            state, why = self._gate[d["id"]]
            self.gate_log[d["id"]] = (state, f"{d.get('file_name')}: {why}" if why else "", d)
            if state not in ("other", "dead"):
                kept.append(d)
        return kept

    def doc(self, doc_id: str, pages: str | None = None, max_chars: int = 12000) -> tuple[dict, dict[int, str]]:
        key = (doc_id, pages, max_chars)
        if key not in self._docs:
            data = self.pms.get("doc", id=doc_id, pages=pages, max_chars=max_chars)
            meta = dict(data.get("document") or {})
            meta.setdefault("_id", doc_id)
            meta["_pages_available"] = data.get("pages_available") or []
            own = pages_of(data)
            pages, doubtful = second_text.overlay(doc_id, own)
            if any(pages[n] != own.get(n) for n in pages):
                meta[second_text.PMS_PAGES] = own  # PMS's own text stays at hand: the dates of both are read (experience._dates)
            if doubtful:
                meta[second_text.KEY] = doubtful
            self._docs[key] = (meta, pages)
        return self._docs[key]

    def template_scan(self, doc_id: str) -> dict[str, Any]:
        """Unfilled-template check over the WHOLE document text (one full read per document, cached)."""
        from .template import read_note, scan, signed_by_both

        with self._lock:
            cached = self._templates.get(doc_id)
        if cached is None:
            record, pages = self.doc(doc_id, pages=None, max_chars=60000)
            cached = {**scan(record, pages), "file_name": record.get("file_name"), "pms_doc_id": doc_id,
                      "signed_by_both": signed_by_both(record.get("notes")), "print": same_paper.fingerprint(pages),
                      "own": (str(record.get("reference_number") or ""), str(record.get("document_date") or "")),
                      "pms_note": read_note(record.get("notes"))}
            if record.get("document_type") in PROOF_RANK and record.get("document_type") != "CA Certificate":
                try:
                    cached["contractor"] = own_paper.other_contractor("\n".join(pages.values()), self.bidder())
                except PMSError:  # no company papers at hand: whose name to look for is not known
                    pass
            with self._lock:
                self._templates[doc_id] = cached
        return cached

    def annotate_templates(self, items: list[dict[str, Any]]) -> None:
        """Attach the template check of each quoted document to its evidence items (structured records excluded)."""
        for e in items:
            if e.get("extracted_by") == "pms_record" or not e.get("pms_doc_id") or "template" in e:
                continue
            try:
                res = self.template_scan(e["pms_doc_id"])
            except Exception as error:  # noqa: BLE001 - a failed read leaves the check undone, never a verdict change
                e["template"] = {"level": "unknown", "note": f"template check unavailable: {type(error).__name__}",
                                 "signals": []}
                continue
            e["template"] = {"level": res["level"], "note": res["note"],
                             "signals": [s for s in res["signals"] if s["strength"] == "strong"][:4]
                             or res["signals"][:3]}
            if res.get("contractor"):
                e["contractor"] = res["contractor"]  # the paper is another company's, the bidder is not on it
            if res.get("pms_note"):
                e["pms_note"] = res["pms_note"]
            if res.get("signed_by_both"):
                e["signed_by_both"] = True
        with self._lock:
            known = {i: self._templates[i] for i in {e.get("pms_doc_id") for e in items} if i in self._templates}
        twice = same_paper.groups({i: r["print"] for i, r in known.items()}, {i: r["own"] for i, r in known.items()})
        for e in items:
            if e.get("pms_doc_id") in twice:
                e["same_paper"] = twice[e["pms_doc_id"]]

    def projects(self) -> list[dict[str, Any]]:
        return self.pms.get("projects", limit=500).get("projects") or []


def doc_ref(meta: dict[str, Any], doc_id: str | None = None) -> dict[str, Any]:
    return {
        "pms_doc_id": doc_id or meta.get("_id") or meta.get("id"),
        "file_name": meta.get("file_name"),
        "document_type": meta.get("document_type"),
        "document_date": meta.get("document_date") or meta.get("issue_date"),
        "project_title": meta.get("project_title"),
        "client": meta.get("client_name") or meta.get("client"),
    }


class EvidenceBag:
    """Evidence items for one criterion; ids are '<criterion>/E<n>'."""

    def __init__(self, criterion_id: str):
        self.cid = criterion_id
        self.items: list[dict[str, Any]] = []
        self.rejected: list[dict[str, Any]] = []
        self.not_used: dict[str, str] = {}  # evidence id -> why it did not decide the verdict
        self._lock = threading.RLock()

    def _next_id(self) -> str:
        return f"{self.cid}/E{len(self.items) + 1}"

    def add_quote(self, meta: dict[str, Any], pages: dict[int, str], quote: str, *, fact: str, supports: str,
                  extracted_by: str, page: int | None = None, values: dict | None = None) -> str | None:
        """Verify ``quote`` against the document's page text; keep it only when it is on the page."""
        check = verify_quote(quote, pages, meta.get("file_name") or "", page, allow_garbled=extracted_by == "llm")
        ref = doc_ref(meta)
        with self._lock:
            kept = self._keep(ref, check, quote, page, fact, supports, extracted_by, values)
            unsure = second_text.doubtful_in(check.get("text") or "", (meta.get(second_text.KEY) or {}).get(check.get("page")) or [])
            if kept and unsure:  # a figure no second reading confirms
                next(e for e in self.items if e["id"] == kept)["doubtful"] = unsure
            return kept

    def _keep(self, ref, check, quote, page, fact, supports, extracted_by, values) -> str | None:
        if not check["verified"]:
            self.rejected.append({**ref, "claimed_page": page, "quote": quote[:300], "fact": fact,
                                  "extracted_by": extracted_by, "project_id": (values or {}).get("project_id"),
                                  "reason": "quote not found on the page text" if not check.get("unreadable") else
                                  f"scan not readable here: {ref.get('file_name')} p.{page} ('{check['unreadable']}')",
                                  **({"unreadable": check["unreadable"]} if check.get("unreadable") else {})})
            return None
        for item in self.items:  # same doc, page, quote and fact: one item
            if item["pms_doc_id"] == ref["pms_doc_id"] and item["page"] == check["page"] and \
                    item["quote"] == check["text"] and item["fact"] == fact:
                return item["id"]
        item = {"id": self._next_id(), **ref, "page": check["page"], "quote": check["text"], "quote_verified": True,
                "verification": {"method": check["method"], "coverage": check["coverage"]},
                "fact": fact, "supports_part": supports, "extracted_by": extracted_by, "values": values or {}}
        if page is not None and page != check["page"]:
            item["verification"]["claimed_page"] = page
        if check["method"] in ("snap", "scan_garbled"):
            item["verification"]["quote_as_written"] = quote[:500]  # the model's wording, for replays; never shown as proof
        if check["method"] == "scan_garbled":
            item["scan_garbled"] = True  # the words are the page's own, misread by the scan: a person checks the page
        item["composite"] = check["method"] == "snap" and " … " in check["text"]  # fragments joined with …
        if check.get("pages") and check["pages"] != [check["page"]]:
            item["verification"]["pages"] = check["pages"]  # a quote that runs over a page break
        self.items.append(item)
        return item["id"]

    def add_record(self, source: str, record: str, *, fact: str, supports: str, meta: dict[str, Any] | None = None,
                   values: dict | None = None) -> str:
        """A structured PMS record (staff register, document metadata): no page text, so no quote to verify; the
        record itself is quoted as it came from PMS."""
        ref = doc_ref(meta or {})
        with self._lock:
            item = {"id": self._next_id(), **ref, "source": source, "page": None, "quote": record,
                    "quote_verified": True, "verification": {"method": "structured_record", "coverage": 1.0},
                    "fact": fact, "supports_part": supports, "extracted_by": "pms_record", "values": values or {},
                    "composite": False}
            self.items.append(item)
        return item["id"]


def part(name: str, check_type: str, verdict: str, explanation: str, evidence_ids: list[str] | None = None, *,
         decided_by: str = "rule", gaps: list[str] | None = None, fixable: list[str] | None = None,
         noncompliance: list[str] | None = None, notes: list[str] | None = None) -> dict[str, Any]:
    return {"part": name, "check_type": check_type, "verdict": verdict, "explanation": explanation,
            "evidence_ids": [i for i in (evidence_ids or []) if i], "decided_by": decided_by,
            "gaps": gaps or [], "fixable": fixable or [], "noncompliance_evidence_ids": noncompliance or [],
            "notes": notes or []}


def not_checked(what: str, check_type: str, why: str = "") -> dict[str, Any]:
    """A stated condition no reader could place: shown, put up for review, and the row never reads Meets past it (policy.finalize). It
    lowers nothing else and is never a reason for Does Not Meet."""
    name = " ".join(what.split())[:160]
    p = part(f"Not checked: {name[:80]}", check_type, "Unable to Verify", f"not checked: {name}{f' ({why})' if why else ''}; read by hand", decided_by="none",
             gaps=[f"not checked: {name[:100]}"])
    p.update(needs_review=[f"not checked: {name}"], unchecked_condition=name, formality=True)
    return p
