"""Split uploaded tender files into base RFP documents and amendments.

Files uploaded in the RFP field or the amendment field keep the user's label. Files that arrive unlabelled are
classified with the iTES heuristics (``ites-cli/lib/rubric.py::_classify_tender_pdfs``): amendment words in the
file name, a "notice" among several files, and a short file whose first page reads like minutes / a corrigendum.
Amendments are ordered by the publication date stated in their own text or file name, then by upload order.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pymupdf as fitz

_AMEND_NAME = ["corrigend", "corriged", "addend", "amend", "prebid", "pre-bid", "pre_bid", "extension", "minutes",
               "clarif", "reply", "replies", "q&a", "qna", "modif", "errata"]
_AMEND_TOKEN = re.compile(r"(?:^|[\s_\-.])(?:mom|date[\s_\-]?(?:ext\w*|i{1,3}|\d+))(?=$|[\s_\-.])", re.I)
_AMEND_TEXT = ["minutes of", "pre-bid", "pre bid", "prebid", "corrigendum", "addendum", "clarification", "replies to",
               "response to queries", "reply to queries", "amendment", "date extension", "extension notice"]


@dataclass
class TenderFile:
    path: Path
    label: str  # "rfp" | "amendment" | "unlabelled" (as uploaded)
    upload_index: int
    role: str = ""  # "rfp" | "amendment" (decided)
    classified_by: str = ""
    published: date | None = None
    published_basis: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.path.name


def _first_page_text(p: Path) -> tuple[str, int]:
    suffix = p.suffix.lower()
    try:
        from .doc_extract import WORD_SUFFIXES, convert_to_pdf, read_text_file

        if suffix in WORD_SUFFIXES:  # C7: the converted PDF (conversion is reused when the file is read)
            p = convert_to_pdf(p)
            suffix = ".pdf"
        if suffix == ".pdf":
            with fitz.open(str(p)) as doc:
                return (doc[0].get_text("text") if len(doc) else "").lower(), len(doc)

        pages = read_text_file(p)
        return (pages[0]["text"] if pages else "").lower(), len(pages)
    except Exception:  # noqa: BLE001 - unreadable: name heuristics only
        return "", 999


def _name_says_amendment(name: str) -> bool:
    low = name.lower()
    return low.startswith("amendment_") or any(k in low for k in _AMEND_NAME) or bool(_AMEND_TOKEN.search(Path(low).stem))


def classify(files: list[TenderFile]) -> tuple[list[TenderFile], list[TenderFile]]:
    base: list[TenderFile] = []
    amend: list[TenderFile] = []
    unlabelled = [f for f in files if f.label == "unlabelled"]
    for f in files:
        if f.label == "rfp":
            f.role, f.classified_by = "rfp", "uploaded in the RFP field"
        elif f.label == "amendment":
            f.role, f.classified_by = "amendment", "uploaded in the amendment field"
        elif _name_says_amendment(f.name):
            f.role, f.classified_by = "amendment", "file name reads like an amendment"
        elif "notice" in f.name.lower() and len(files) > 1:
            f.role, f.classified_by = "amendment", "a notice uploaded with other files"
        elif f.path.suffix.lower() in {".html", ".htm", ".txt"}:
            f.role, f.classified_by = "amendment", "an HTML/TXT file (RFPs are PDFs)"
        else:
            f.role, f.classified_by = "rfp", "default for an unlabelled PDF / Word file"
        (base if f.role == "rfp" else amend).append(f)
    # A short unlabelled "base" file whose first page reads like minutes / a corrigendum is an amendment.
    if len(base) > 1:
        for f in list(base):
            if f.label != "unlabelled":
                continue
            text, n = _first_page_text(f.path)
            if n <= 15 and any(k in text for k in _AMEND_TEXT):
                base.remove(f)
                f.role, f.classified_by = "amendment", "short file whose first page reads like an amendment"
                amend.append(f)
    if not base and amend and unlabelled:
        biggest = max((f for f in amend if f.label == "unlabelled"), key=lambda x: x.path.stat().st_size, default=None)
        if biggest is not None:
            amend.remove(biggest)
            biggest.role, biggest.classified_by = "rfp", "largest unlabelled file (no RFP otherwise)"
            base.append(biggest)
    return base, amend


_PUB_PATTERNS = [
    re.compile(r"(?i)\bpublish(?:ed)?(?:\s+on)?[\s:_-]*(\d{1,2})[./-](\d{1,2})[./-](\d{4})"),
    re.compile(r"(?i)\b(?:issued|notice)\s+(?:on|date[d]?)[\s:]*(\d{1,2})[./-](\d{1,2})[./-](\d{4})"),
]
_NAME_DATE = re.compile(r"(?<!\d)(\d{1,2})[._-](\d{1,2})[._-](\d{4})(?!\d)")


def _mk(d: str, m: str, y: str) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def publication_date(f: TenderFile, text: str) -> tuple[date | None, str]:
    for pat in _PUB_PATTERNS:
        m = pat.search(text or "")
        if m and (d := _mk(*m.groups())):
            return d, f"text: '{m.group(0).strip()}'"
    m = _NAME_DATE.search(f.name)
    if m and (d := _mk(*m.groups())):
        return d, f"file name: '{m.group(0)}'"
    return None, "no publication date found; upload order used"


def order_amendments(amend: list[TenderFile], texts: dict[str, str]) -> list[TenderFile]:
    """Oldest first: publication date from the text (or file name) when every file has one, else upload order."""
    for f in amend:
        f.published, f.published_basis = publication_date(f, texts.get(f.name, ""))
    if all(f.published for f in amend):
        return sorted(amend, key=lambda f: (f.published, f.upload_index))
    for f in amend:
        if f.published:
            f.published_basis += " (not used: another amendment has no date, so upload order is used)"
    return sorted(amend, key=lambda f: f.upload_index)


# S2: amendment wording. A file without it (eProc / portal page, tender notice, NIT, newspaper advert) is a NOTICE:
# a source for tender_meta only - never of corrigenda_changes or criteria rows.
AMENDMENT_WORDING = re.compile(r"(?i)corrigend|addend|amendment|\bamended\b|extension|\bextended\b|\brevised\b|"
                               r"\bmodified\b|modification|pre-?\s?bid|clarification|replies|minutes\s+of|errata")


def _heading_area(text: str) -> str:
    """C6: where a document says what it is - its first ~400 characters and its CAPITALISED heading lines near the top
    (portal pages carry 'Corrigendum' in menus and lists further down)."""
    t = text or ""
    caps = [ln.strip() for ln in t.splitlines()[:40]
            if 5 <= len(ln.strip()) <= 120 and sum(ch.isupper() for ch in ln) >= 0.7 * max(1, sum(ch.isalpha() for ch in ln))]
    return t[:400] + "\n" + "\n".join(caps)


def is_notice(name: str, text: str) -> bool:
    return not (AMENDMENT_WORDING.search(name or "") or AMENDMENT_WORDING.search(_heading_area(text)))


def _shingles(text: str, k: int = 5) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {tuple(words[i:i + k]) for i in range(max(0, len(words) - k + 1))}


def rfp_overlap(text: str, base_shingles: set) -> float:
    """S2a: share of a file's 5-word shingles that also occur in the base RFP (1.0 = a copy of RFP text)."""
    sh = _shingles(text)
    return len(sh & base_shingles) / len(sh) if len(sh) >= 20 else 0.0
