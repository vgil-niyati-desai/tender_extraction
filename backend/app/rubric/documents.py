"""The list of documents to be submitted, read for what the documents prove.

'Mandatory documents: 1. Copy of GST registration 2. Work orders of similar projects 3. ISO certificate (if available) 4. Tender fee
receipt 5. Format A' - a paper that itself proves a registration or a qualification is a condition of bidding; a form, a letter, a
fee or an index is paperwork. When a bid row already states the condition the paper is added to it as proof; otherwise the item
becomes a row. 'If available' goes to ``applies_if``: the row is optional, nobody is refused for lacking it."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .relations import _content, category, earns_marks, flat, is_bid, standards
from .separate import _COUNTING

_DOCS = r"(?:documents?|papers|certificates|enclosures|attachments)"
_HANDED_IN = r"(?:submit\w*|upload\w*|enclos\w*|attach\w*|furnish\w*|provid\w*|produc\w*|scann\w*|accompan\w*)"
_LEAD = re.compile(
    rf"(?i)\b(?:mandatory|following|required|necessary|supporting|relevant|requisite|essential|qualifying|eligibility|pre-?\s?qualification)\s+(?:\w+\s+){{0,3}}{_DOCS}\b"
    rf"|\b{_DOCS}\s+(?:\w+\s+){{0,2}}(?:required|to\s+be\s+{_HANDED_IN}|(?:must|shall|should)\s+be\s+{_HANDED_IN})"
    rf"|\b(?:list|check-?\s?list)\s+of\s+(?:\w+\s+){{0,3}}{_DOCS}\b"
    rf"|\b{_HANDED_IN}\s+(?:\w+\s+){{0,4}}(?:following|below)\b[^.;]{{0,40}}{_DOCS}"
    rf"|\b(?:bidders?|tenderers?|applicants?|firms?|agenc(?:y|ies)|vendors?)\s+(?:\w+\s+){{0,3}}?(?:submit|upload|enclose|attach|furnish)\w*\s+(?:\w+\s+){{0,3}}?(?:following|below)\b[^.;]{{0,60}}:")
# lists for another purpose: joining the portal, claiming an exemption, the price bid, what the winner brings
_OTHER_LIST = re.compile(r"(?i)\bregistration\s+process|\bparticulars\b|\b(?:bidder|company)\s+information|\b(?:enrol|vendor\s+registration|portal\s+registration)|\bafter\s+(?:the\s+)?award|\b(?:successful|selected)\s+(?:bidder|agency|vendor|firm|tenderer)|\binvoices?\b|\bpayments?\b|"
                         r"\bbills?\b|\bexemptions?\b|\brefund|\b(?:price|financial|commercial)\s+(?:bid|proposal|part|cover|envelope)|\bagreement\b|\bmarks?\b|\bscor(?:e|ing)\b|\bhand-?\s?over|\btraining\b|\bdeliver(?:y|ables)\b|\bwarranty\b")
_ITEM = re.compile(r"^\s*(?:\(?(?P<n>\d{1,2}(?:\.\d{1,2}){1,3}|\d{1,2}|[a-z]|[A-Z]|[ivx]{1,4})[.)]\s*(?!\d)|(?P<d>\d{1,2}(?:\.\d{1,2}){1,3})\s+(?=[A-Z])|(?P<b>[\u2022\u25aa\u25cf\u27a2\uf000-\uf0ff\u2713\u2714*\u2013-]|o(?=\s+[A-Z]))\s*|"
                   r"(?P<t>\d{1,2})\s+(?=[A-Z])|(?P<alone>\d{1,2}|[a-z])\s*$)(?P<rest>.*)$")
_INLINE = re.compile(r"(?<=[\s:;,.])(?=\(?(?:[ivx]{1,4}|[a-j]|\d{1,2})[.)]\s*[A-Z])")
_END = re.compile(r"^\s*(?:\d{1,2}\.\d{1,2}|(?i:section|chapter|part|clause|note)\b|[A-Z][A-Z\s/&-]{9,}$)")
# the sentence or heading that announces the list, not one that mentions documents in passing
_ANNOUNCES = re.compile(rf"(?i)\b(?:following|below(?:\s+mentioned)?|as\s+under)\b|\b(?:list|check-?\s?list)\s+of\b|[:\-\u2013]\s*$")
_FILE_NAME = re.compile(r"(?i)\.(?:pdf|docx?|xlsx?|zip|rar|jpe?g)\b")

_PAPERWORK = re.compile(
    r"(?i)^\W*(?:(?:duly\s+)?(?:filled|signed|sealed|stamped|completed)[\w\s,&-]{0,40}\b(?:form|format|tender|bid|document|annexure|proposal)|forms?\b|formats?\b|annexures?\b|appendix|pro-?\s?forma|schedules?\b|cover(?:ing)?\s+letter|"
    r"(?:bid|tender|proposal|offer)\s+(?:form|letter|document|fee|cost|submission)|letter\s+of\s+(?:bid|tender|submission|offer|intent)|index\b|check-?\s?list|table\s+of\s+contents|"
    r"(?:price|financial|commercial|technical)\s+(?:bid|proposal|offer|compliance|specification)|boq\b|bill\s+of\s+quantit|brochure|catalogue|data\s*sheet|presentation|approach|methodology|work\s+plan|project\s+plan)")
_FEE = re.compile(r"(?i)\b(?:emd|earnest\s+money|bid\s+security|tender\s+fee|document\s+(?:fee|cost)|processing\s+fee|cost\s+of\s+(?:the\s+)?(?:tender|bid|rfp)|demand\s+draft|transaction\s+(?:id|receipt)|payment\s+receipt)\b")
_FORMALITY = re.compile(r"(?i)\b(?:acceptance\s+of|accept(?:ing|s)?\s+(?:all\s+)?(?:the\s+)?terms|no[\s-]+deviation|integrity\s+pact|bank\s+(?:account\s+)?details|cancelled\s+cheque|non-?\s?disclosure|power\s+of\s+attorney|"
                        r"authori[sz](?:ation|ed)\s+(?:letter\s+)?(?:for|of|to)\s+(?:the\s+)?(?:signator|sign|represent)|curriculum\s+vitae|\bcvs?\b|resumes?)\b")
_CLAIM = re.compile(r"(?i)\b(?:exemptions?|benefits?|relaxations?|concessions?|preference|claim\w*)\b")
NAMES_A_PAPER = 170  # characters: a longer item of a list is a condition written out, with a row of its own as a rule
_OPTIONAL = re.compile(r"(?i)\bif\s+(?:available|any|applicable|held|obtained|registered)\b|\boptional\b|\bdesirable\b|\bpreferabl[ey]\b|\bwherever\s+(?:available|applicable)\b")

# what a paper proves: (kind, the words of the paper, the words of a row that states the condition, category, title)
_KINDS: tuple[tuple[str, str, str, str, str], ...] = (
    ("gst", r"\bgst(?:in|n)?\b|\bgoods\s+(?:and|&)\s+services?\s+tax|\bservice\s+tax|\bvat\b", r"\bgst(?:in|n)?\b|\bgoods\s+(?:and|&)\s+services?\s+tax", "tax_registration", "GST registration"),
    ("pan", r"\bpan\b(?!\s*-?\s*india)|\bpermanent\s+account", r"\bpan\b(?!\s*-?\s*india)|\bpermanent\s+account", "tax_registration", "PAN"),
    ("itr", r"\bincome\s*-?\s*tax\s+(?:returns?|assessment)|\bitrs?\b|\bi\.?t\.?\s+returns?", r"\bincome\s*-?\s*tax\s+return|\bitrs?\b|\bi\.?t\.?\s+returns?", "tax_registration", "Income-tax returns"),
    ("epf", r"\be\.?p\.?f\b|\bprovident\s+fund|\bpf\s+registration", r"\bepf\b|\bprovident\s+fund|\bpf\b", "tax_registration", "EPF registration"),
    ("esi", r"\besic?\b|\bstate\s+insurance", r"\besic?\b|\bstate\s+insurance", "tax_registration", "ESI registration"),
    ("msme", r"\bmsmed?\b|\budyam\b|\bnsic\b|\bssi\s+(?:registration|certificate)", r"\bmsmed?\b|\budyam\b|\bnsic\b", "registration_class", "MSME / Udyam registration"),
    ("licence", r"\b(?:trade|labou?r|electrical|factory|shops?)\s+(?:and\s+establishments?\s+)?licen[cs]es?\b", r"\blicen[cs]e", "registration_class", "Licence"),
    ("oem", r"\b(?:manufacturer|oem|principal)(?:['\u2019]?s)?\s+(?:\w+\s+){0,2}?(?:authori[sz]\w+|certificates?|letters?)|\bmaf\b|\b(?:dealer|partner|distributor)ship\s+(?:certificate|letter)|\bauthori[sz]ation\s+(?:\w+\s+){0,2}?from\s+(?:the\s+)?(?:oem|manufacturer|principal)",
     r"\boem\b|\bmanufacturer|\bmaf\b", "oem_authorization", "OEM authorisation"),
    ("blacklisting", r"\bblack-?\s?list|\bdebar", r"\bblack-?\s?list|\bdebar", "blacklisting_debarment", "Non-blacklisting"),
    ("solvency", r"\bsolvency\b", r"\bsolvency\b", "net_worth", "Solvency"),
    ("networth", r"\bnet\s*-?\s*worth\b", r"\bnet\s*-?\s*worth\b", "net_worth", "Net worth"),
    ("accounts", r"\baudited\b|\bbalance\s+sheets?|\bprofit\s*(?:and|&|/)\s*loss|\bfinancial\s+statements?|\bturn-?\s?over\b|\bannual\s+accounts?", r"\bturn-?\s?over\b|\bnet\s*-?\s*worth\b|\bbalance\s+sheet|\baudited\b", "turnover", "Audited accounts and turnover"),
    ("experience", r"\bwork\s*-?\s*orders?\b|\bpurchase\s+orders?\b|\b(?:completion|performance|experience|satisf\w+|client|go-?\s?live)\s+(?:\w+\s+)?(?:certificates?|reports?|letters?)|\b(?:proofs?|evidence|details|documents?|list)\s+(?:\w+\s+){0,3}?(?:experience|similar\s+(?:works?|projects?)|clients?|projects?\s+(?:executed|completed))|\bexperience\s+(?:in|of|proofs?)\b",
     r"\bexperience\b|\bsimilar\s+(?:works?|projects?)|\b(?:executed|completed|implemented)\b", "experience_similar_works", "Experience"),
    ("entity", r"\b(?:certificates?|proof|deed)\s+(?:of\s+)?incorporation|\bincorporation\s+(?:certificates?|proof|deed)|\bincorporated\b|\bregistration\s+(?:certificate|proof|deed|of\s+(?:the\s+)?(?:firm|company|agency|bidder|organi[sz]ation|society))|\bcertificate\s+of\s+registration|\bpartnership\s+deed|\bmemorandum\b|\barticles\s+of\s+association|\bshops?\s+(?:and|&)\s+establishment|\b(?:company|firm|agency)\s+registration|\blegal\s+(?:status|entity)",
     r"\bincorporat|\bregistered\b|\blegal\s+(?:status|entity)|\bregistration\s+(?:of|under)", "legal_entity", "Registration of the bidder"),
    ("iso", r"\biso\b", r"\biso\b", "certification", "ISO certification"),
    ("security", r"\bvapt\b|\bsecurity\s+audit\s+(?:certificate|report)", r"\bvapt\b|\bsecurity\s+audit|\bvulnerab", "product_certification", "Security audit certificate"),
    ("ipr", r"\bipr\b|\bcopyright\b|\btrade\s*mark\b|\bpatent\b", r"\bipr\b|\bcopyright|\btrade\s*mark|\boem\b|\bown(?:s|ed|ership)?\b", "oem_authorization", "Ownership of the product"),
    ("office", r"\b(?:proof|address|details)\s+of\s+(?:\w+\s+){0,3}?office", r"\b(?:local|support|branch|registered|service)\s+office|\boffice\s+(?:in|at|address)\b", "local_presence", "Office"),
    ("staff", r"\bhr\s+certificate|\bemployee\s+(?:count|strength)|\b(?:number|no\.?)\s+of\s+employees|\b(?:list|proof|details)\s+of\s+(?:\w+\s+){0,3}?(?:employees|manpower|staff|personnel)", r"\b(?:employees|manpower|staff|personnel|professionals)\b", "manpower_strength", "Staff strength"),
)
_RX = tuple((k, re.compile(p, re.I), re.compile(r, re.I), c, t) for k, p, r, c, t in _KINDS)


@dataclass
class Item:
    text: str
    label: str
    file: str
    page: int
    lead: str


def proves(text: str) -> list[str]:
    """The registrations and qualifications a listed paper proves; [] for paperwork."""
    t = re.sub(r"\s+", " ", text).strip()
    if _FEE.search(t) or _CLAIM.search(t) or _FORMALITY.search(t) and not re.search(r"(?i)\bblack-?\s?list|\bdebar", t):
        return []
    if re.search(r"[.\u2026_]{5,}", t) or _COUNTING.search(t):
        return []  # a form to fill in; a rule on which experience counts
    if _PAPERWORK.search(t) and not re.search(r"(?i)\b(?:cop(?:y|ies)\s+of|certificates?\s+of)\b", t):
        return []
    kinds = [k for k, rx, _r, _c, _t in _RX if rx.search(t)]
    if "entity" in kinds and set(kinds) & {"gst", "pan", "epf", "esi", "msme", "licence"} and not re.search(r"(?i)\bincorporation\b|\bpartnership\s+deed|\bmemorandum\b|\bof\s+(?:the\s+)?(?:firm|company|agency|bidder)\b|\b(?:company|firm)\s+registration", t):
        kinds.remove("entity")  # 'GST registration certificate' is no proof of incorporation
    if "iso" in kinds and any(x.startswith("iso") for x in standards(t)):
        kinds.remove("iso")
    return kinds + sorted(standards(t) - {"gst", "gstin", "pan", "epf", "esi", "esic", "udyam"})


def listed_documents(pages: list[dict]) -> list[Item]:
    """The items of every 'documents to be submitted' list, across a page break."""
    out: list[Item] = []
    lines = []
    for p in pages:
        for ln in (p.get("text") or "").splitlines():
            parts = _INLINE.split(ln) if len(_INLINE.findall(ln)) >= 3 else [ln]  # '(i) GST certificate (ii) PAN card (iii) ...'
            lines += [(p.get("file", ""), int(p.get("page") or 0), x) for x in parts if x.strip() or len(parts) == 1]
    k = 0
    while k < len(lines):
        file, page, ln = lines[k]
        nxt = lines[k + 1][2] if k + 1 < len(lines) and lines[k + 1][0] == file else ""
        head = re.sub(r"\s+", " ", ln).strip()
        joined = f"{head} {nxt.strip()}" if not _ITEM.match(nxt) else head
        m = _LEAD.search(joined)
        heading = len(head) <= 110 and not re.search(r"[.;,]\s*$", head) and not re.match(r"[a-z]", head)
        if not m or len(head) > 260 or re.search(r"\.{4,}|\u2026{2,}", joined) or _LEAD.search(head) is None and m.start() >= len(head) or not (_ANNOUNCES.search(head) or heading and _LEAD.search(head)):
            k += 1
            continue
        before = " ".join(x[2] for x in lines[max(0, k - 2):k] if x[0] == file)
        items, last = _items(lines, k + 1, file, joined)
        if len(items) >= 2 and not _OTHER_LIST.search(joined) and not _OTHER_LIST.search(before[-160:]) and sum(bool(_FILE_NAME.search(i.text)) for i in items) < 2:
            out += items
            k = last
        else:
            k += 1
    return out


def _items(lines: list[tuple[str, int, str]], at: int, file: str, lead: str) -> tuple[list[Item], int]:
    items: list[Item] = []
    style = None
    loose = 0
    k = at
    while k < len(lines) and lines[k][0] == file and len(items) < 45:
        ln = lines[k][2]
        text = re.sub(r"\s+", " ", ln).strip()
        m = _ITEM.match(ln) if text else None
        kind = next((g for g in ("n", "d", "b", "t", "alone") if m and m.group(g)), None)
        mark = m.group(kind) if kind else ""
        if kind in ("t", "alone"):
            kind = "row" if mark.isdigit() else "letter"
        elif kind in ("n", "d"):
            kind = "digit" if mark.isdigit() else "digit." if mark[0].isdigit() else "letter"
        if m and (style is None or kind == style):
            if style in ("digit", "row") and items and mark == "1":
                break  # another list begins
            style = style or kind
            items.append(Item(m.group("rest").strip(), "" if kind == "b" else mark, file, lines[k][1], lead))
            loose = 0
        elif not items:
            loose += bool(text)
            if loose > 4 or _END.match(ln) and loose > 1:
                break  # no list follows the lead
        elif _END.match(ln) and kind not in ("b", "letter"):  # '4.6 Consortium bidding' after item 12
            break
        elif text:
            if re.match(r"(?i)page\s+\d+|\d+\s*\|\s*page|signature\s+of\s+the\s+bidder", text):
                pass  # a footer between two items
            elif len(items[-1].text) + len(text) <= 420:
                items[-1].text = f"{items[-1].text} {text}".strip()
            else:  # a long item: its first lines name the paper, the list goes on after it
                loose += 1
                if loose > 8:
                    break
        k += 1
    if items:  # what follows the last item is the next clause: only its own sentence belongs to it
        items[-1].text = re.split(r"(?<=[.;])\s+(?=[A-Z])", items[-1].text)[0][:260]
    for i in items:  # the tick column of a checklist
        i.text = re.sub(r"(?i)\s*\(?\b(?:yes|submitted)\s*/\s*(?:no|not\s+submitted)\b\)?.*$", "", i.text).strip()
    return [i for i in items if len(i.text) >= 3], k


def _states(row: dict, kind: str) -> bool:
    text = " ".join([str(row.get(k) or "") for k in ("title", "requirement", "evidence_required")] + [str(v.get("text") or "") for v in row.get("variants") or [] if isinstance(v, dict)])
    entry = next((e for e in _RX if e[0] == kind), None)
    if entry is None:
        return kind in standards(text)
    if kind in ("entity", "accounts", "experience") and category(row) == entry[3]:
        return True
    if kind == "entity" and category(row) in ("tax_registration", "blacklisting_debarment", "experience_similar_works", "turnover"):
        return False
    return bool(entry[2].search(text)) and (kind not in ("accounts", "experience") or category(row) in ("turnover", "net_worth", "profitability", "experience_similar_works", "technical_capacity"))


def _new_words(paper: str, row: dict) -> bool:
    """The row does not already name this paper, in its proof or in its own text."""
    own = _content(paper)
    return len(own - _content(f"{row.get('requirement') or ''} {row.get('evidence_required') or ''}")) > 0.4 * len(own)


def _names(text: Any, kind: str) -> bool:
    entry = next((e for e in _RX if e[0] == kind), None)
    return kind in standards(text) if entry is None else bool(entry[1].search(str(text or "")))


def use_listed_documents(rows: list[dict], pages: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """Every listed paper that proves a qualification goes to the bid row it proves, or becomes a bid row."""
    out = list(rows)
    stats = {"listed": 0, "attached": 0, "promoted": 0, "added": 0}
    several = len({p.get("file") for p in pages}) > 1
    used = {str(r.get("id") or "") for r in out}
    n = len(out)
    for item in listed_documents(pages):
        kinds = proves(item.text)
        if not kinds or earns_marks({"requirement": item.text}) or len(item.text) > 420:
            continue
        stats["listed"] += 1
        label = f"{item.file} p.{item.page}" if several else f"p.{item.page}"
        short = len(item.text) <= NAMES_A_PAPER
        optional = short and bool(_OPTIONAL.search(item.text))
        paper = short and not re.search(r"(?i)\b(?:must|shall|should|permissible|allowed)\b", item.text)  # the name of a paper, not a sentence
        missing = []
        for kind in kinds:
            stating = [r for r in out if is_bid(r) and _states(r, kind)]
            own = next((e[3] for e in _RX if e[0] == kind), "certification")
            row = next((r for r in stating if category(r) == own), stating[0] if stating else None)
            if row is None:
                missing.append(kind)
            elif paper and not _names(row.get("evidence_required"), kind) and _new_words(item.text, row):
                proof = str(row.get("evidence_required") or "").strip().rstrip(".;")
                row["evidence_required"] = f"{proof}; {item.text} ({label})" if proof else f"{item.text} ({label})"
                stats["attached"] += 1
        if not missing or missing == ["entity"] and len(kinds) > 1 or not paper and len(missing) < len(kinds):
            continue
        same = next((r for r in out if str(r.get("stage") or "") == "submission" and str(r.get("status") or "active") == "active" and flat(item.text)[:60] in flat(r.get("requirement"))
                     and len(str(r.get("requirement") or "")) <= 2 * len(item.text) + 60), None)
        if same is not None:
            same["stage"] = "bid"
            entry = next((e for e in _RX if e[0] == missing[0]), None)
            if category(same) in ("", "other") and entry:
                same["category"] = entry[3]
            stats["promoted"] += 1
            row = same
        else:
            entry = next((e for e in _RX if e[0] == missing[0]), None)
            while f"PQ-H{n}" in used:
                n += 1
            used.add(f"PQ-H{n}")
            row = {"id": f"PQ-H{n}", "rfp_sl_no": item.label or "documents", "title": entry[4] if entry else f"{missing[0].upper()} certificate", "requirement": (item.text if re.search(r"(?i)\b(?:must|shall|should)\b", item.text) else f"{item.lead.strip().rstrip(' :.-')}: {item.text}")[:900],
                   "source_quote": item.text, "rfp_page": label, "stage": "bid", "status": "active", "category": entry[3] if entry else "certification",
                   "evidence_required": item.text, "clause_text": f"{item.lead}\n{item.text}", "harvested": True}
            if several:
                row["source_file"] = item.file
            out.append(row)
            stats["added"] += 1
        if optional and not row.get("applies_if"):
            row["applies_if"] = "optional: asked for only if available"
    return out, stats
