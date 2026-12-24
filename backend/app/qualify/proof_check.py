"""May a row's Meets stand? A second judge that never saw the first one's answer (approach B, 'fresh proof').

It gets the complete condition, the bid date, the bidder's name and the quoted papers, nothing else: not the verdict, not the
reasons, not which quotes decided. It takes the condition apart and copies, for each thing asked, the words of a paper that
show it. Code trusts none of it: see ``verify``.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from datetime import date
from typing import Any

from . import proof_figures as F
from . import proof_text as X
from .quotes import verify_quote

AROUND, MOST = 1500, 30000  # characters of a page shown around a quote; of all papers together

LIST_SYSTEM = (
    "You check ONE condition of a public tender against papers of one bidder. Nobody has judged it yet. A condition often asks "
    "several things in one sentence, and the papers often show only some of them. Your task is to find what is NOT shown.\n"
    "1. Take the condition apart into every single thing it asks, from its first word to its last. Every restricting word "
    "must stand in one entry: each amount, number, percentage, unit, period, date, name, place, certificate, kind of work, "
    "kind of client, kind of company, 'each', 'only', 'not', 'own', and everything after 'and', 'with', 'having', "
    "'including', 'of which'. 'words' are copied from the condition exactly, without any change. One demand per entry, never "
    "two. Only a choice ('A, B or C', 'A / B', 'any two of A, B and C') is ONE entry, with all its options copied in full; it is "
    "'yes' when enough of its options are shown. A paper the condition wants handed in is an entry too.\n"
    "Together the entries hold every word of the condition. The bidder bids alone: where the condition also names a consortium partner, "
    "lead member or associate, only the bidder has to show it. A clause that asks nothing of this bidder, because it only explains how "
    "something is counted or applies to another kind of bidder ('in case of MSME', 'for the purpose of ...'), is an entry with "
    "'shown': 'rule'; never use 'rule' for anything this bidder has to be, to have or to have done.\n"
    "2. 'who': who or what must show it, in one to three words (bidder, client, office, each employee ...).\n"
    "3. 'proof': the words of the papers that show it, copied exactly and kept short. The words must say it themselves. Not a "
    "proof: something similar, a broader or narrower thing, a paper of another company or person, a cancelled or expired "
    "paper, what is usual or likely. For a figure copy the value with its year; one proof for each year, project or person "
    "that is needed. For a period, an age or a validity copy the date; years in a line of work need the date "
    "of a paper about such work, not the date the company was founded. Do no sums: code does them. One good proof is enough "
    "where nothing has to be counted. Each proof is [number of the paper, \"exact words\", \"which one: the year, or the project's "
    "client as written in the paper; else empty\"].\n"
    "4. 'shown': 'yes' only when the proofs cover the complete entry, every word of it; 'no' when the papers do not say it; "
    "'cannot tell' when they are unclear. For a figure 'yes' means that all values needed are copied. When in doubt never "
    "'yes'. 'missing': what is not shown, in a few words; leave it out when 'yes'.\n"
    "Reply with JSON on ONE line without spaces or line breaks between the fields: {\"asked\":[{\"words\":\"...\",\"who\":\"...\","
    "\"proof\":[[1,\"...\",\"...\"]],\"missing\":\"...\",\"shown\":\"yes|no|cannot tell|rule\"}]}")

REJECT_SYSTEM = (
    "You sit on the committee of a public tender and look for the strongest honest reason to reject one bidder on ONE "
    "condition. Go through the condition word by word and ask of each demand: which paper states exactly this? Look for a "
    "demand no paper states (an extra demand after 'and', 'with', 'having', 'of which'; a kind, name, place, number, period or "
    "'each'), a figure or date that does not reach what is asked (calculate it), a paper of another company or person, a paper that is "
    "expired, cancelled, provisional or about something else. Do not invent a demand the condition does not state, and do not "
    "use a missing signature, a possible forgery or a general wish for more papers. If the papers state everything the "
    "condition asks, there is no reason: say so.\n"
    "Reply with JSON {\"reason\": \"<the strongest reason, one or two sentences>\", \"words\": \"<the words of the condition "
    "that are not proven, copied exactly; empty if there is no reason>\", \"reject\": \"yes|no\"}")


def windows(text: str, quotes: list[str]) -> str:
    """The page around its quotes; the whole page when it is short or a quote is not found on it."""
    if len(text) <= 2 * AROUND:
        return text
    spans = []
    for q in quotes:
        for piece in (x.strip() for x in q.split("…")):
            words = [re.escape(w) for w in piece.split()]
            m = re.search(r"\s*".join(words), text, re.I) if words else None
            if m:
                spans.append((max(0, m.start() - AROUND), min(len(text), m.end() + AROUND)))
    if not spans:
        return text[:2 * AROUND]
    spans.sort()
    out = [list(spans[0])]
    for a, b in spans[1:]:
        if a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return "\n[...]\n".join(text[a:b] for a, b in out)


def shown_papers(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the judge reads of each paper: number, type, date and the text around the quotes (the same text the code checks)."""
    out, left = [], MOST
    for n, p in enumerate(papers, 1):
        text = "\n[next page]\n".join(windows(str(t), p.get("quotes") or []) for _, t in
                                      sorted((p.get("pages") or {}).items(), key=lambda x: int(x[0])))[:max(left, 0)]
        left -= len(text)
        out.append({"n": n, "type": p.get("type") or "paper", "date": p.get("date"), "text": text})
    return out


def message(condition: str, bid_date: date | None, bidder: str, shown: list[dict[str, Any]], estimate: Any = None) -> str:
    head = (f"Condition: {condition}\n\nLast day for bids: {bid_date.strftime('%d.%m.%Y') if bid_date else 'not known'}\n"
            f"Bidder: {bidder or 'not named'}\n")
    if estimate and _OF_ESTIMATE.search(condition):
        head += f"Estimated cost of the tender, as the tender itself states it: {estimate}\n"
    return head + "".join(f"\n=== Paper {p['n']}: {p['type']}{', dated ' + str(p['date']) if p['date'] else ''} ===\n{p['text']}\n"
                          for p in shown)


def papers_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The quoted papers of an arena case, in the order they are quoted. The row's verdict, reasons and facts are not read."""
    out: dict[str, dict[str, Any]] = {}
    for e in case.get("evidence") or []:
        p = out.setdefault(e["paper"], {"name": e["paper"], "type": e.get("type"), "date": e.get("date"), "client": e.get("client"),
                                        "project": e.get("project"), "pages": dict((case.get("pages") or {}).get(e["paper"]) or {}), "quotes": []})
        p["quotes"].append(str(e.get("quote") or ""))
    for p in out.values():
        if not p["pages"]:  # a record of the document system has no page: the record itself is its text
            p["pages"] = {"1": "\n".join(p["quotes"])}
    return list(out.values())


def bidder_line(bidder: dict[str, Any] | str | None) -> str:
    if not isinstance(bidder, dict):
        return str(bidder or "")
    return ", ".join([str(bidder.get("name") or "")] + [f"{k.upper()} {bidder[k]}" for k in ("pan", "cin") if bidder.get(k)])


# ---------------------------------------------------------------- what code checks

_TOKEN = re.compile(r"[A-Za-z0-9₹%]+")
_FREE = set("""the a an of in on at to by for from with as is are be been being was were has have had having shall should must will may can and
also it its their they this that these those which who whose such there here into upon if any other than etc ie eg viz per under bidder bidders
tenderer tenderers agency agencies vendor vendors applicant applicants firm company companies organisation organization participant party parties
interested participating prospective eligible possess possesses possessing hold holds holding submit submits submitted furnish provide provided
provides least minimum min not less more or above s nos no number i ii iii iv v vi vii viii ix x b c d e g following below respective said
bid bids tender proposal rfp he she own itself main lead member consortium partner partners firms held requirement requirements subject clause evidenced valid jv joint venture service provider however note further mandatory compulsory during made undertaken received filed earned maintained obtained documentary example case namely both rs inr rupees only of""".split())
# words that restrict wherever they stand; they are never free when nobody accounts for them
_TIGHT = {"not", "only", "each", "every", "all", "no", "own", "itself", "both"}
# '... as lead member of a consortium', 'in joint venture', 'as a partner firm': in which part the work was done is a condition; 'the bidder or consortium partner should have' is not
_ROLE = re.compile(r"\b(?:as|in|through)\s+(?:an?\s+|the\s+)?(?:(?:lead|main|prime|sole)\s+)?(?:members?|partners?|consortium|joint\s+venture|jv)\b(?:\s+(?:of|in)\s+(?:an?\s+|the\s+)?(?:consortium|joint\s+venture|jv)|\s+(?:member|partner|firm))?", re.I)
_HAND_IN = re.compile(r"\b(?:cop(?:y|ies)\s+of|self[\s-]*attested|certificates?\s+(?:from|by|duly|of|shall|should|to)|supporting\s+documents?|documentary\s+(?:proof|evidence)|"
                      r"to\s+be\s+(?:submitted|enclosed|attached|furnished|provided)|(?:should|shall|must)\s+be\s+(?:attached|enclosed|submitted|furnished)|"
                      r"evidence\s+of|in\s+support\s+(?:of|to)|as\s+per\s+annexure|undertaking|letter\s*head|submit|enclos\w+|furnish)\b", re.I)


def _toks(text: str) -> list[tuple[str, int, int]]:
    return [(m[0].lower(), m.start(), m.end()) for m in _TOKEN.finditer(text or "")]


def _find(words: str, tokens: list[tuple[str, int, int]], taken: set[int] = frozenset(), fold: bool = False) -> list[int] | None:
    """Where words stand in a text, token by token (spacing and punctuation do not count). Pieces joined with '...' each stand in it."""
    out: list[int] = []
    names = [t[0] for t in tokens]
    for piece in re.split(r"…|\.{3,}", words or ""):
        want = [X.fold(t[0]) if fold else t[0] for t in _toks(piece)]
        if not want:
            continue
        at = [i for i in range(len(names) - len(want) + 1) if names[i] == want[0] and names[i:i + len(want)] == want]
        if not at:
            return None
        best = min(at, key=lambda i: (len(taken & set(range(i, i + len(want)))), i))
        out += range(best, best + len(want))
    return out or None


def _spread(words: str, condition: str, tokens: list[tuple[str, int, int]], taken: set[int]) -> list[int] | None:
    """'valid GST' of 'valid Provident Fund, GST, PAN': all words stand in one sentence in this order. What is left out between them is not
    covered by this entry, so another one has to account for it."""
    want = [t[0] for t in _toks(words)]
    best = None
    for lo, hi in sorted({_sentence(condition, t[1]) for t in tokens}):
        inside = [i for i, t in enumerate(tokens) if lo <= t[1] < hi]
        for start in (i for i in inside if want and tokens[i][0] == want[0]):
            got, at = [start], start
            for w in want[1:]:
                later = [i for i in inside if i > at and tokens[i][0] == w]
                if not later:
                    break
                at = next((i for i in later if i not in taken), later[0])
                got.append(at)
            if len(got) == len(want) and (best is None or got[-1] - got[0] < best[-1] - best[0]):
                best = got
    return best


def hand_in(condition: str, proof_asked: str) -> set[int]:
    """Token numbers of the condition that only say which papers are to be handed in. They are named, not part of what must be met.
    None when the condition is nothing else."""
    tokens = _toks(condition)
    out: set[int] = set()
    if proof_asked:
        for piece in [proof_asked] + re.split(r"[.;]\s+|\n", proof_asked):
            out |= set(_find(piece, tokens) or [])
    for lo, hi in sorted({_sentence(condition, t[1]) for t in tokens}):  # 'Rs. 50' does not end a sentence
        sentence = condition[lo:hi]
        if _HAND_IN.search(sentence) and not re.search(r"\b(?:bidder|agency|firm|company|vendor|provider)\b.{0,40}\b(?:have|has|possess|hold|be)\b(?!\s+to\s+(?:furnish|submit|provide|enclose|upload|attach))", sentence, re.I) \
                and not re.match(r"\W*(?:the\s+|a\s+)?(?:main\s+|lead\s+)?(?:bidder|agency|firm|company|vendor|tenderer)", sentence, re.I):
            out |= {i for i, t in enumerate(tokens) if lo <= t[1] < hi}
    left = [t for i, t in enumerate(tokens) if i not in out and t[0] not in _FREE]
    return out if left else set()


_NEGATIONS = {X.fold(w) for w in ("not", "no", "cancelled", "suspended", "withdrawn", "except", "without", "never")}


class Paper:
    """One quoted paper: the text the judge read, and what is known about whose it is."""

    def __init__(self, shown: dict[str, Any], record: dict[str, Any], bidder: dict[str, Any] | None, condition: str = ""):
        known = re.findall(r"[A-Za-z]{3,}", f"{(bidder or {}).get('name') or ''} {record.get('client') or ''} {condition}")
        self.n, self.type, self.text = shown["n"], str(shown["type"] or ""), X.repair(shown["text"], known)
        self.kind = X.kind(self.type, self.text)
        self.tokens = [(X.fold(w), a, b) for w, a, b in _toks(self.text)]
        self.date = next((d for _, _, d in F.dates(str(shown.get("date") or ""))), None)
        self.key = str(record.get("project") or record.get("client") or "") or None
        self.client = record.get("client")
        self.bidder = bidder or {}

    def cell(self, words: str) -> list[int] | None:
        """'Net Worth 43,56,83,937': a row's label and one of its later cells, with nothing but other cells between them."""
        cells = F.plain_amounts(words)
        if len(cells) != 1 or not re.search(r"[A-Za-z]{3,}", words[:cells[0][0]]):
            return None
        label, value = [X.fold(t[0]) for t in _toks(words[:cells[0][0]])], [t[0] for t in _toks(words[cells[0][0]:cells[0][1]])]
        names = [t[0] for t in self.tokens]
        for i in range(len(names) - len(label) + 1):
            if names[i:i + len(label)] == label:
                for j in range(i + len(label), min(len(names) - len(value) + 1, i + len(label) + 40)):
                    if re.search(r"[A-Za-z]{2,}", self.text[self.tokens[i + len(label) - 1][2]:self.tokens[j][1]]):
                        break
                    if names[j:j + len(value)] == value:
                        return list(range(j, j + len(value)))
        return None

    def year_row(self, words: str) -> list[int] | None:
        """'Financial Year 2023-2024 61,46,39,455' of a table whose other columns were left out: the page itself must give this amount this year."""
        cells, named = F.plain_amounts(words), F.years(words)
        rest = [t[0] for t in _toks(words) if not re.search(r"\d", t[0])]
        if len(cells) != 1 or len(named) != 1 or any(w not in ("financial", "year", "fy", "f", "y", "rs", "inr", "turnover", "annual", "net", "worth", "profit") for w in rest):
            return None
        value, names = [t[0] for t in _toks(words[cells[0][0]:cells[0][1]])], [t[0] for t in self.tokens]
        for j in range(len(names) - len(value) + 1):
            if names[j:j + len(value)] == value and F.table_year(self.text, self.tokens[j][1]) == named[0][2]:
                return list(range(j, j + len(value)))
        return None

    def stitched(self, words: str) -> list[int] | None:
        """Pieces of one place joined without dots: in order, at most four, close together, and no 'not' or 'cancelled' left out between them.
        What is calculated is the page's own text from the first piece to the last."""
        want, names = [X.fold(t[0]) for t in _toks(words)], [t[0] for t in self.tokens]
        if len(want) < 4:
            return None
        for start in (i for i, n in enumerate(names) if n == want[0]):
            got, k, pieces = [start], 1, 1
            while k < len(want):
                at = got[-1] + 1
                if at < len(names) and names[at] == want[k]:
                    got.append(at)
                else:
                    pair = want[k:k + 2]
                    jump = next((j for j in range(at, min(at + 40, len(names))) if names[j:j + len(pair)] == pair), None)
                    if jump is None or pieces == 4 or _NEGATIONS & set(names[at:jump]):
                        break
                    got.append(jump)
                    pieces += 1
                k += 1
            if len(got) == len(want):
                return got
        return None

    def quote(self, words: str) -> tuple[int, int] | None:
        words = X.repair(words)
        at = _find(words, self.tokens, fold=True) or self.cell(words) or self.year_row(words) or self.stitched(words)
        if not at and len(_toks(words)) >= 2 and _find(words, _toks(self.type)):
            return 0, 0  # what kind of paper it is: the judge was told so in its heading; it proves no figure and no name
        if not at:  # a scan that misread letters: the app's own matcher, which refuses a changed figure, name or 'not'
            got = verify_quote(words, {1: self.text}, "", 1, allow_garbled=True) if len(_toks(words)) >= 3 else {"verified": False}
            place = self.text.find(got["text"]) if got["verified"] else -1
            return (place, place + len(got["text"])) if place >= 0 else None
        if len(at) < 2 and len(self.tokens[at[0]][0]) < 4 and not self.tokens[at[0]][0].isdigit():
            return None
        return self.tokens[min(at)][1], self.tokens[max(at)][2]

    def names_bidder(self) -> bool:
        joined = re.sub(r"[^a-z0-9]+", "", self.text.lower())
        cores = [[w for w in re.findall(r"[a-z0-9]+", n.lower()) if w not in ("limited", "ltd", "private", "pvt", "the")]
                 for n in re.split(r"\(|\)|earlier:|formerly", str(self.bidder.get("name") or ""))]
        return any(c and "".join(c[:3]) in joined for c in cores)

    def of_somebody_else(self) -> str | None:
        """The other company a paper names when it never names the bidder (by name, PAN, CIN or a GSTIN that holds the PAN)."""
        low = re.sub(r"[^a-z0-9]+", " ", self.text.lower())
        joined = low.replace(" ", "")
        ids = [str(self.bidder.get(k) or "").lower() for k in ("pan", "cin")]
        if any(len(i) >= 8 and i in joined for i in ids):
            return None
        for name in re.split(r"\(|\)|earlier:|formerly", str(self.bidder.get("name") or "")):
            core = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("limited", "ltd", "private", "pvt", "the")]
            if core and "".join(core[:3]) in joined:
                return None
            for m in _COMPANY.finditer(self.text):  # the same name with a letter or two misread
                words = [w for w in re.findall(r"[a-z0-9]+", m[0].lower()) if w not in ("limited", "ltd", "private", "pvt", "the", "m", "s")]
                if any(SequenceMatcher(None, "".join(core[:3]), "".join(words[i:i + len(core[:3])])).ratio() >= 0.9 for i in range(len(words))):
                    return None
        other = _COMPANY.search(self.text)
        person = re.search(r"\bName\s*:\s*[A-Z][A-Z .]{3,40}|\b(?:Mr|Mrs|Ms|Shri|Smt)\.?\s+[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*", self.text)
        if (self.kind in ("founding", "accounts", "assessed", "auditor") or _COMPANY_PAPERS.search(self.type)) and (other or person):
            return (other or person)[0].strip()[:80]
        client = set(re.findall(r"[a-z]{4,}", str(self.client or "").lower())) - {"limited", "private", "bank", "company"}
        others = [m[0].strip() for m in _COMPANY.finditer(self.text) if not client & set(re.findall(r"[a-z]{4,}", m[0].lower()))]
        return others[0][:80] if others else None

    def dead(self, bid: date | None) -> str | None:
        """Why a certificate does not count on the bid date (DECISIONS.md, 14: a certificate that is renewed or assessed must be issued by then)."""
        said = F.dates(self.text)
        if bid and self.kind in ("assessed", "auditor"):
            issued = [d for a, _, d in said if not _ENDS.search(self.text[max(0, a - 60):a]) and re.search(r"(?:date\s+of\s+issue|issue\s+date|issued\s+on|\bdated?)\s*[:\-]?\s*$", self.text[max(0, a - 24):a], re.I)]
            late = min(issued, default=None) if issued else self.date if self.date and (not said or min(d for _, _, d in said) > bid or
                                                                                        self.kind == "auditor" and self.date in [d for _, _, d in said]) else None
            if late and late > bid:  # the record's own date may be the day a certificate ends: it counts only when the paper does not say otherwise
                return f"it is dated {late:%d.%m.%Y}, after the last day for bids"
        if self.kind in ("work", "accounts", "auditor"):
            return None
        last = [d for a, _, d in F.dates(self.text) if _ENDS.search(self.text[max(0, a - 60):a])]
        if bid and last and max(last) < bid:
            return f"it ended on {max(last):%d.%m.%Y}, before the bid date"
        m = re.search(r"\b(?:is|status\s*:?|stands?|been|certificate)\s+(?:\w+\s+){0,2}?(suspended|cancelled|canceled|withdrawn|revoked)\b", self.text, re.I)
        if m:
            return f"the paper says '{m[0]}'"
        return None


_COMPANY = re.compile(r"\b(?:[A-Z][A-Za-z&.]*\s+){1,6}(?:PRIVATE\s+LIMITED|Private\s+Limited|PVT\.?\s+LTD|Pvt\.?\s+Ltd|LIMITED|Limited|LTD|Ltd|LLP)\b")
_COMPANY_PAPERS = re.compile(r"\bCA\b|chartered|auditor|turnover|net\s*worth|\bISO\b|CMMI|\bGST|\bPAN\b|income\s*tax|\bITR\b|solvency|bank|incorporation|provident|\bE?PF\b|\bESIC?\b|"
                             r"financial\s+statement|balance\s+sheet|udyam|msme", re.I)  # the type is free text
_ENDS = re.compile(r"(?:expir\w*|valid(?:ity)?\s*(?:is\s+)?(?:up\s*to|until|till|to|upto|thru|through|period|date)|renewal\s+due|valid\s+from\b[^\n]{4,30}\bto)(?:\s+(?:date|on|the))?\W*$", re.I)


# ---------------------------------------------------------------- figures: code calculates, the judge only copies

_METRICS = {
    "turnover": re.compile(r"turn\s*-?\s*over|\brevenues?\b|gross\s+receipts|income\s+from\s+operations|\bsales\b|total\s+income", re.I),
    "net worth": re.compile(r"net\s*-?\s*worth|net\s+assets?(?:\s+value)?|(?:share\s*holders?|owners?|proprietors?)['’]?\s*(?:funds?|equity)|total\s+equity", re.I),
    "profit": re.compile(r"\bprofit(?:s|ab\w+)?\b|\bPAT\b|loss[\s-]making", re.I),
    "solvency": re.compile(r"solven\w+|liquid\s+assets?|credit\s+(?:limit|facilit\w+)|working\s+capital|overdraft", re.I),
    "capital": re.compile(r"(?:paid[\s-]*up|authori[sz]ed)\s+(?:share\s+)?capital", re.I),
}
_OTHER_TABLE = re.compile(r"total\s+assets|orders?\s+in\s+hand|order\s+book|bids?\s+quoted|\bEBITDA\b", re.I)
_UNSURE = re.compile(r"provisional|un-?\s?audited|projected|estimated\s+(?:figures|turnover)|consolidated\s+group|group\s+turnover", re.I)
_AT_MOST = re.compile(r"\b(?:not|never)\s+(?:be\s+)?(?:exceed\w*|more\s+than|above|over|older|later)|\bat\s+most\b|\bmaximum\b|\bup\s*to\b|(?<!not )(?<!no )(?<!not be )\bless\s+than\b|\bwithin\b|\bbelow\b|"
                      r"\bno\s+more\s+than\b", re.I)
_AVERAGE, _SUM = re.compile(r"\baverage\b|\bavg\b", re.I), re.compile(r"\b(?:cumulative|aggregate|total|combined|together|sum)\b", re.I)
_N_OF = re.compile(rf"\b(?:any|at\s*least|in|for|minimum(?:\s+of)?)?\s*({F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?:years?\s+)?(?:out\s+)?of\s+(?:the\s+)?(?:last|past|preceding|previous)?\s*({F.NUMBER})\b", re.I)
_EACH = re.compile(r"\b(?:each|every|all|per\s+annum|per\s+year|consecutive|consistently|annual(?:ly)?)\b", re.I)
_LAST_N = re.compile(rf"\b(?P<w>last|past|preceding|previous|prior|latest|immediately\s+preceding|immediate\s+past)\s+(?:audited\s+)?(?P<n>{F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?:nos?\.?\s+)?"
                     r"(?P<mid>(?:\w+\s+){0,3}?)(?P<u>years?|yrs?\b\.?|months?|FYs?|F\.\s?Ys?)", re.I)
_LAST_N2 = re.compile(rf"\b(?P<n>{F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?P<mid>(?:immediately\s+|consecutive\s+|preceding\s+|previous\s+|financial\s+)+)(?P<u>years?)", re.I)
_LAST_ONE = re.compile(r"\b(?:last|latest|previous|preceding)\s+(?:published\s+)?(?:audited\s+)?(?:financial\s+(?:year|report|statement)|audited|FY|balance\s+sheet)", re.I)
_SPAN = re.compile(rf"(?<![\w.])(?P<n>{F.NUMBER})\s*\+?\s*(?:\(\s*\w+\s*\)\s*)?(?:[-–]\s*)?(?P<mid>(?:full\s+|completed\s+)?)(?P<u>years?|yrs?\b\.?|months?)\b", re.I)
_DECADE = re.compile(r"\b(?:a|one|the\s+(?:last|past))\s+decade\b", re.I)
_STAFF = re.compile(r"employees?|personnel|professionals?|developers?|staff|engineers?|resources|manpower|persons?|members|experts?|programmers?|testers?", re.I)
_THINGS = re.compile(r"projects?|works?|orders?|clients?|customers?|banks?|departments?|organi[sz]ations?|engagements?|assignments?|contracts?|implementations?|societies|"
                     r"institutions?|installations?|ministr\w+|states?|municipal\w*|corporations?|entit\w+|PSUs?|sites?|modules?|users?|branches|locations?|certificates?|documents?|members?|solutions?", re.I)
_PEOPLE = re.compile(rf"(?<![\d./-])(\d{{1,3}}(?:,\d{{3}})*)(?=\s*(?:\w+\s+){{0,4}}?(?:{_STAFF.pattern}|people|heads?|nos)\b)", re.I)
_ANY_ROLE = set("""full time fulltime permanent regular qualified technically technical skilled software professional trained experienced total number nos employees staff personnel
persons people the and its own direct roll rolls payroll dedicated manpower resources working minimum least more than hundred fifty twenty""".split())
_CLIENT_NOUN = re.compile(r"clients?|customers?|banks?|departments?|organi[sz]ations?|societies|institutions?|ministr|municipal|corporations?|entit|PSUs?", re.I)
_REFERENCE = re.compile(r"(?:\bclause|\bannexures?|\bform|\bsection|\bsr\.?\s*no\.?|\bsl\.?\s*no\.?|\brule|\bITB|\bpara|\bappendix|\bschedule|\btable|\barticle|\bpoint|\bformat|\bno\.|\bAct,?|\bActs?,?\s*(?:of\s+)?|"
                        r"\bAct,?\s*(?:19|20)\d\d\s*(?:/|or|and|&|,)|(?:19|20)\d\d\s*(?:/|or)|\blot-?|\bdt\.?)\s*[-:(]?\s*$", re.I)


def _sentence(condition: str, at: int) -> tuple[int, int]:
    """The sentence or numbered line round a place."""
    stops = [m.end() for m in re.finditer(r"[.;](?=\s+[A-Z(•\-\d])|\n|•", condition)]
    stops = [s for s in stops if not re.search(r"(?:\bi\.\s?e|\be\.\s?g|\bviz|\bNos?|\bRs|\bCrs?|\bSr|\bSl|\bM/s|\bF\.\s?Y|\bYrs?|\bPvt|\bLtd|\bGovt|(?:^|\s)[a-zA-Z\d]|\b[ivx]+)\.$", condition[:s].rstrip(), re.I)]
    return max([s for s in stops if s <= at] + [0]), min([s for s in stops if s > at] + [len(condition)])


def _clause(c: str, a: int, b: int, lo: int, hi: int) -> str:
    """The part of a sentence round a place, between commas, 'with', 'and'."""
    cut = r"[;,](?!\d)|\bwith\b|\band\b|\bhaving\b"
    left = [m.end() for m in re.finditer(cut, c[lo:a], re.I)]
    right = re.search(cut, c[b:hi], re.I)
    return c[lo + (left[-1] if left else 0):b + right.start() if right else hi]


def _label_of(page: str, at: int, metric: str) -> str | None:
    """None when an amount stands under the asked kind of figure: in its own row, or, in a table with one row per year, in its heading. Else what it stands under."""
    before = page[max(0, at - 2500):at]
    cells = F.plain_amounts(before)
    row = before[cells[-1][1]:] if cells else before
    while cells and not re.search(r"[A-Za-z]{3,}", re.sub(r"(?i)\b(?:INR|Rs|year|ended|march|FY|financial)\b", "", row)):
        if F.years(row):
            break  # a row that begins with its year: the heading names the figure
        cells.pop()
        row = before[cells[-1][1]:] if cells else before
    if _METRICS[metric].search(row[-400:]) and not F.years(row[-60:]):
        found = [(m.start(), k) for k, r in _METRICS.items() for m in r.finditer(row)] + [(m.start(), "other") for m in _OTHER_TABLE.finditer(row)]
        last = max(found)[1]
        return None if last == metric or re.search(r"[|\n]", row[max(m.end() for m in _METRICS[metric].finditer(row)):]) is None else last
    found = [(m.start(), k) for k, r in _METRICS.items() for m in r.finditer(before)] + [(m.start(), m[0]) for m in _OTHER_TABLE.finditer(before)]
    last = max(found, default=(0, "no label"))[1]
    if last != metric:
        return last
    own = re.findall(r"[A-Za-z]{4,}", re.sub(r"(?i)\b(?:crores?|lakhs?|rupees|indian|national|equivalent|amount|ended|year|financial|march|audited|turnover|only|average|annual)\b", "", row[-160:]))
    return " ".join(own[-4:]) if own and cells and not F.years(row[-160:]) and not _METRICS[metric].search(row[-160:]) else None


class Figures:
    """Every figure of the condition must be used up by one of the calculations below, on values that stand in the judge's proofs."""

    def __init__(self, condition: str, bid: date | None, estimate: float | None = None):
        self.c, self.bid, self.estimate = condition, bid, estimate
        self.done: list[tuple[int, int]] = []      # places of figures that code calculated and found satisfied
        self.problems: list[tuple[int, int, str]] = []
        self.papers: list[Paper] = []              # the quoted papers that are the bidder's and still count
        self.kind = ""                             # what is being calculated: 'money', 'standard', 'period', 'count'
        self.kinds: dict[tuple[int, int], str] = {}

    def used(self, a: int, b: int) -> bool:
        return any(x < b and a < y for x, y in self.done) or any(x < b and a < y for x, y, _ in self.problems)

    def ok(self, a: int, b: int) -> None:
        self.done.append((a, b))
        self.kinds[a, b] = self.kind

    def bad(self, a: int, b: int, why: str) -> None:
        self.problems.append((a, b, why))
        self.kinds[a, b] = self.kind

    # -- reading the condition

    def reference(self, lo: int, hi: int) -> date | None:
        text = self.c[lo:hi]
        for a, b, d in sorted(F.dates(text) + F.month_years(text)):
            if re.search(r"\b(?:as\s+(?:on|of|at)|end(?:ing|ed)(?:\s+(?:on|in))?|by|till|until|up\s*to)\W*(?:the\s+|date\s+)*$", text[max(0, a - 28):a], re.I):
                return d
        return self.bid

    def asked_years(self, lo: int, hi: int) -> tuple[list[int], list[tuple[int, int]]]:
        """(first years of the financial years asked, places read) in a stretch of the condition."""
        text = self.c[lo:hi]
        named = [(a + lo, b + lo, y) for a, b, y in F.years(text)]
        listed = [x for x in named if not re.search(r"\b(?:as\s+(?:on|of|at)|end(?:ing|ed)(?:\s+on)?|prior\s+to|before|after|since|up\s*to|till)\W*(?:FY\s*)?$", self.c[max(0, x[0] - 24):x[0]], re.I)]
        m = _LAST_N.search(text) or _LAST_N2.search(text)
        n = int(F.number(m["n"]) or 0) if m and not m["u"].lower().startswith("month") else 0
        if listed:
            got = sorted({y for _, _, y in listed})
            if len(listed) == 2 and re.fullmatch(r"\s*(?:to|till|[-–—])\s*(?:FY\s*)?", self.c[listed[0][1]:listed[1][0]], re.I):
                got = list(range(got[0], got[-1] + 1))
            places = [(a, b) for a, b, _ in listed]
            if n and (n == len(got) or n < len(got)):
                places.append((m.start() + lo, m.end() + lo))
            elif n and n > len(got) and len(got) > 1:  # 'last three years 2022-23, 2023-24': the tender's own slip, the named ones count
                places.append((m.start() + lo, m.end() + lo))
            elif n:
                return [], []
            return got, places
        if n and self.bid:
            end = self.reference(lo, hi) or self.bid
            prior = re.search(r"(?:prior\s+to|before)\s+(?:FY\s*)?$", self.c[max(0, named[0][0] - 20):named[0][0]], re.I) if named else None
            if prior:
                got = [named[0][2] - n + i for i in range(n)]
            else:
                got = F.last_years(end, n)
            return got, [(m.start() + lo, m.end() + lo)] + [(a, b) for a, b, _ in named]
        one = _LAST_ONE.search(text)
        if (one or named) and self.bid:
            got = F.last_years(self.reference(lo, hi) or self.bid, 1)
            return got, [(a, b) for a, b, _ in named]
        return [], []

    # -- values in the proofs

    @staticmethod
    def values(proofs: list[dict[str, Any]], metric: str) -> tuple[dict[int, list[float]], list[float], str | None]:
        """({first year: amounts}, amounts without a year, why a value was refused) of one kind of figure."""
        by_year: dict[int, list[float]] = {}
        loose: list[float] = []
        why = None
        for p in proofs:
            paper, (a, b) = p["paper"], p["at"]
            quote = paper.text[a:b]
            amounts = [(x, y, v, c) for x, y, v, c in F.money(quote)]
            amounts += [(x, y, v, None) for x, y, v in F.plain_amounts(quote) if not any(x < y2 and x2 < y for x2, y2, _, _ in amounts)]
            amounts.sort()
            amounts = [x for x in amounts if not any(x[0] < y[1] and y[0] < x[1] for y in F.years(quote))]
            page = paper.text
            if not amounts and len(F.years(quote)) == 1:  # only the year of a table row is quoted: its amount is read from the page
                near = [x for x in F.plain_amounts(page) if b <= x[0] < b + 80][:1]
                amounts = [(x - a, y - a, v, None) for x, y, v in near if F.table_year(page, x) == F.years(quote)[0][2]]
            if not amounts:
                continue
            under = [_label_of(page, a + x[0], metric) for x in amounts]
            amounts = [x for x, u in zip(amounts, under) if u is None]
            if not amounts:
                why = why or f"the figure quoted for {metric} stands under '{next(u for u in under if u)}'"
                continue
            if re.search(r"\bUSD\b|US\s?\$|\bNRs\b|\bEUR\b", page[max(0, a - 400):b]) and not re.search(r"\bINR\b|Rs\b|₹", page[max(0, a - 400):b]):
                why = why or "the figures are not in rupees"
                continue
            unsure = _UNSURE.search(page[max(0, a - 600):b + 300])
            if unsure:
                why = why or f"the paper calls the figures '{unsure[0]}'"
                continue
            scale = 1.0
            head = re.findall(r"(?:in|₹|Rs\.?|INR)\s*\.?\s*(?:₹|Rs\.?|INR)?\s*(?:in\s+)?\(?\s*(crores?|cr|lakhs?|lacs?|thousands?|millions?|hundreds?)\b", page[:b], re.I)
            if head and all(c is None and abs(v) < 1e7 for _, _, v, c in amounts):
                scale = {"hundred": 100.0, "hundreds": 100.0, "thousands": 1e3}.get(head[-1].lower(), F.UNITS.get(head[-1].lower(), 1.0))
            if any(c not in (None, "INR") for _, _, _, c in amounts):
                why = why or "the figures are not in rupees"
                continue
            own = [y for _, _, y in F.years(quote)]
            told = [y for _, _, y in F.years(str(p.get("of") or "") + " ")] or [int(y) for y in re.findall(r"^\s*((?:19|20)\d\d)\s*$", str(p.get("of") or ""))]
            told = [y for y in told if any(y == z for _, _, z in F.years(page))]
            for i, (x, _, v, c) in enumerate(amounts):
                v *= scale if c is None else 1.0
                year = own[i] if len(own) == len(amounts) else F.table_year(page, a + x) or (told[0] if len(told) == len(amounts) == 1 else None)
                if year is None:
                    loose.append(v)
                else:
                    by_year.setdefault(year, []).append(v)
        return by_year, loose, why

    @staticmethod
    def stated_average(p: dict[str, Any], metric: str, asked_years: list[int]) -> list[float]:
        """The average a certificate states itself, when its page names exactly the years asked."""
        paper, (a, b) = p["paper"], p["at"]
        quote = paper.text[a:b]
        cells = F.plain_amounts(quote)
        named = {y for _, _, y in F.years(paper.text)}
        if len(cells) != 1 or not _AVERAGE.search(quote) or named != set(asked_years) or _UNSURE.search(paper.text) or re.search(r"\bUSD\b|\bin\s+(?:lakhs?|crores?|lacs?)", paper.text, re.I):
            return []
        return [cells[0][2]] if _METRICS[metric].search(quote) else []

    def on_page(self, metric: str, year: int) -> list[float]:
        """The figure of a year the judge did not copy, read from a quoted paper itself: under the asked label, in rupees, one value only."""
        for paper in self.papers:
            page = paper.text
            if not _METRICS[metric].search(page) or _UNSURE.search(page) or re.search(r"\bUSD\b|US\s?\$|\bNRs\b|\bEUR\b", page) and not re.search(r"\bINR\b|Rs\b|₹|rupees", page, re.I) or \
                    re.search(r"\bin\s+(?:₹\s*|Rs\.?\s*|INR\s*)?(?:in\s+)?(?:lakhs?|lacs?|crores?|thousands?|'?000)|Amt\.?\s*in", page, re.I):
                continue
            got = {v for x, _, v in F.plain_amounts(page) if abs(v) >= 1e4 and F.table_year(page, x) == year and _label_of(page, x, metric) is None}
            if len(got) == 1:
                return list(got)
        return []

    def yearly(self, a: int, b: int, lo: int, hi: int, asked: float, metric: str, proofs: list[dict[str, Any]]) -> None:
        """One amount asked of the bidder's accounts: the right years, the right way of adding up, then the comparison."""
        words = self.c[lo:hi]
        got, places = self.asked_years(lo, hi)
        if not got:
            slo, shi = _sentence(self.c, a)
            got, places = self.asked_years(slo, shi)
        by_year, loose, why = self.values(proofs, metric)
        if got and not any(x[2] == got[-1] for x in F.years(self.c)) and self.bid and got[-1] not in by_year and \
                got == F.last_years(self.bid, len(got)) and self.bid < date(got[-1] + 1, 10, 31):
            got = [y - 1 for y in got]  # the accounts of a year are audited by October: before that the last audited years count
        most = bool(_AT_MOST.search(self.c[max(lo, a - 40):a]))
        clause = _clause(self.c, a, b, lo, hi)
        if _AVERAGE.search(words) and not _AVERAGE.search(clause) and re.search(r"\b(?:each|every)\b|per\s+(?:year|annum)", clause, re.I):
            words = clause
        good = (lambda v: v <= asked + 0.5) if most else (lambda v: v >= asked - 0.5) if asked > 0 else (lambda v: v > 0)
        what = "a positive value" if asked <= 0 else f"Rs {asked:,.0f}"
        if not got:
            if metric in ("solvency", "capital"):
                vals = loose + [v for vs in by_year.values() for v in vs]
                if vals and good(max(vals)):
                    self.ok(a, b)
                else:
                    self.bad(a, b, why or f"no quoted {metric} figure reaches {what}")
                return
            vals = [v for vs in by_year.values() for v in vs] + loose
            if asked <= 0 and vals and all(good(v) for v in vals):
                self.ok(a, b)
            elif vals and all(good(v) for v in vals):
                self.ok(a, b)
            else:
                self.bad(a, b, why or f"no year is named for the {metric} asked, and the quoted values do not all reach {what}")
            return
        for y in got:
            if y not in by_year and (own := self.on_page(metric, y)):
                by_year[y] = own
        n_of = _N_OF.search(words)
        any_one = re.search(r"\b(?:any\s+(?:one|1)|one\s+(?:out\s+)?of|either)\b", words, re.I)
        have = {y: by_year[y] for y in got if y in by_year}
        if any(max(v) - min(v) > 0.01 * max(abs(x) for x in v) + 1 for v in have.values()):
            if any(not good(x) for v in have.values() for x in v) and not _AVERAGE.search(words):
                self.bad(a, b, f"two quoted papers give different {metric} figures for one year")
                return
        low = {y: (max(v) if most else min(v)) for y, v in have.items()}
        fy = lambda ys: ", ".join(f"{y}-{(y + 1) % 100:02d}" for y in ys)  # noqa: E731
        if n_of and not _AVERAGE.search(words) and int(F.number(n_of[1]) or 0) < int(F.number(n_of[2]) or 0) and int(F.number(n_of[1]) or 0) >= 1:
            need = int(F.number(n_of[1]))
            fine = sum(1 for v in low.values() if good(v)) >= need
            places.append((n_of.start() + lo, n_of.end() + lo))
        elif any_one and not _AVERAGE.search(words):
            fine = any(good(v) for v in low.values())
        else:
            missing = [y for y in got if y not in low]
            stated = [v for p in proofs for v in self.stated_average(p, metric, got)] if missing and _AVERAGE.search(words) else []
            if stated and good(max(stated) if most else min(stated)):
                missing, low = [], {got[0]: stated[0]}
            if missing:
                self.bad(a, b, why or f"no {metric} figure quoted for {fy(missing)}")
                return
            if _AVERAGE.search(words):
                fine = good(sum(low.values()) / len(low))
            elif _SUM.search(words):
                fine = good(sum(low.values()))
            else:
                fine = all(good(v) for v in low.values())
        if fine:
            self.ok(a, b)
            for x in places:
                self.ok(*x)
        else:
            self.bad(a, b, why or f"the quoted {metric} figures for {fy(got)} do not reach {what} the way the condition counts them")

    def worth(self, a: int, b: int, asked: float, count: int, together: bool, proofs: list[dict[str, Any]]) -> None:
        """An amount asked of past work: enough different projects with a quoted amount that reaches it."""
        best: dict[str, float] = {}
        for p in proofs:
            paper, (x, y) = p["paper"], p["at"]
            quote = paper.text[x:y]
            vals = [v for _, _, v, c in F.money(quote) if c == "INR"]
            if not [1 for *_, c in F.money(quote) if c != "INR"] and not re.search(r"\bNRs\b|USD|US\s?\$", paper.text[max(0, x - 20):y]):
                vals += [v for _, _, v in F.plain_amounts(quote)]
            if vals:
                key = _label(p)
                best[key] = max(best.get(key, 0.0), max(vals))
        most = bool(_AT_MOST.search(self.c[max(0, a - 40):a]))
        if together:
            fine = sum(best.values()) >= asked - 0.5
        else:
            fine = not most and sum(1 for v in best.values() if v >= asked - 0.5) >= max(count, 1)
        self.ok(a, b) if fine else self.bad(a, b, f"no {'sum of quoted amounts' if together else 'quoted amount' + (f' of {count} different projects' if count > 1 else '')} reaches Rs {asked:,.0f}")


def _label(p: dict[str, Any]) -> str:
    """Which project or client a proof belongs to: what the document system says, else the name the judge gives, if it stands in the paper."""
    paper = p["paper"]
    if paper.key:
        return paper.key.lower()
    named = [t[0] for t in _toks(str(p.get("of") or ""))]
    if named and _find(str(p.get("of")), paper.tokens):
        return " ".join(named)
    return f"paper {paper.n}"


# ---------------------------------------------------------------- periods, counts, standards, names

_STANDARD = re.compile(r"\b(?:ISO|IEC|IS|BS|TL|SOC|PCI)\b[\s/:A-Za-z-]{0,12}?(?P<n>\d{4,5}(?:-\d)?)(?:\s*[:\-]\s*(?P<v>(?:19|20)\d\d))?", re.I)
_MORE_STANDARD = re.compile(r"(?<![\d.,/-])(?P<n>\d{5}(?:-\d)?|9001|9000|14001)(?:\s*[:\-]\s*(?P<v>(?:19|20)\d\d))?(?![\d,])")
_LEVEL = re.compile(r"\b(?:Level|ML|SEI[\s-]*CMM)\s*[-–:]?\s*(?P<n>\d|V|IV|III|II|I)\b", re.I)
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}
_AGE = re.compile(r"existence|in\s+(?:the\s+)?(?:\w+\s+){0,3}business|operat\w+|incorporat\w+|establish\w*|registered|experience|\bfield\b|since|track\s+record|standing|presence|continuous\w*|\bheld\b|holding|working\s+in|engaged|years?\s+old", re.I)
_TRADE = re.compile(r"\b(?:sector|field|industry|domain)\b|\bline\s+of\b|\bexperience\s+(?:in|of|with)\b|\bbusiness\s+of\b|\bengaged\s+in\b", re.I)
_RETURNS = re.compile(r"\breturns?\b|\bITRs?\b|balance\s+sheets?|audited\s+(?:accounts|financial)|P\s*&\s*L|profit\s*(?:&|and)\s*loss", re.I)
_ORDINARY = set("""bidder bidders tenderer agency company companies firm firms the a an and or of in on at by for from to with as is should shall must have has
government govt govt. central state public private sector psu psus psa pse limited ltd ltd. pvt pvt. llp act acts indian india partnership proprietorship
proprietary registered registration certificate certificates certification certifications valid copy copies proof annual average turnover net worth
financial year years fy rs inr crore crores cr lakh lakhs lacs rupees no nos project projects work works order orders client clients software
development system systems service services solution solutions application applications implementation support technical experience minimum last
any all each every only not two three four five six seven eight nine ten one information technology it ites ites. ites/it member lead main consortium
partner joint venture jv audited auditor statutory chartered accountant ca balance sheet profit loss statement income tax returns return
department departments ministry ministries corporation corporations organisation organisations organization undertaking undertakings bank banks
co-operative cooperative society societies entity legal board power attorney resolution level maturity quality standard management security
design supply maintenance operation cloud web mobile data centre center office employees personnel staff professionals payroll goods
fys sei fy's msmes bod udin api apis sla slas sme smes it/ites their its this that those such it's being been are be were was who which where whose bid date due submission rfp nit tender liquid assets
certified accredited authorized authorised authorities authority competent institution institutions iso iec bs tl is ii iii iv i v s m/s oem osd msme mse
erp cbs positive number permanent account provident fund group similar completed ongoing bidder's agency's firm's company's enterprise""".split())
_SAME = {"gst": r"\bGST|goods\s+(?:and|&)\s+services?\s+tax", "gstin": r"\bGST", "epf": r"\bEPF|\bPF\b|provident\s+fund", "epfo": r"\bEPF|provident\s+fund", "pf": r"\bE?PF\b|provident\s+fund",
         "esi": r"\bESI|employees['’]?\s+state\s+insurance", "esic": r"\bESI|employees['’]?\s+state\s+insurance", "pan": r"\bPAN\b|permanent\s+account|income\s*-?\s*tax",
         "tan": r"\bTAN\b|tax\s+deduction", "cmmi": r"\bCMMI", "cmm": r"\bCMMI?", "udyam": r"udyam", "bfsi": r"bank|insurance|financ", "bfsi/psu": r"bank|insurance|financ",
         "ulb": r"municipal|nagar", "ipr": r"copyright|patent|trade\s*mark", "gumasta": r"shop|establishment|incorporation|corporate\s+identity"}


def _either(stretch: str, between: str) -> bool:
    """Two options are alternatives: an 'or' or '/' joins the stretch and no 'and' or 'with' does."""
    return re.search(r"\bor\b|/", stretch, re.I) is not None and not re.search(r"\band\b|&|\bwith\b|\bplus\b", between, re.I)


def _names(words: str) -> list[str]:
    """Names an entry holds which a proof has to show: short forms with capitals inside ('MeitY', 'NASSCOM') and places ('in Patna')."""
    out = []
    for m in re.finditer(r"[A-Za-z][A-Za-z&]*(?:-[A-Za-z]+)*", words):
        w, before = m[0], words[:m.start()]
        if w.lower() in _ORDINARY or len(w) < 2 or any(x in F.WORDS or x[:3] in F.MONTHS for x in w.lower().split("-")) or \
                re.search(r"\d$|(?:inclusive|exclusive|including|excluding|excl|incl)\.?\s+(?:of\s+)?(?:all\s+)?$", before, re.I):
            continue
        capitals = sum(ch.isupper() for ch in re.sub(r"s$", "", w))
        if capitals >= 2 and "-" not in w or re.fullmatch(r"[A-Z]{2,}(?:-[A-Za-z]+)+", w):
            out.append(w)
        elif w[0].isupper() and w[1:].islower() and re.search(
                r"\b(?:in|at|near|within|Government\s+of|State\s+of|city\s+of)\s+(?:the\s+)?(?:[A-Z][a-z]+(?:\s*,\s*|\s+and\s+|\s+or\s+|\s*&\s*))*$", before):
            out.append(w)
    return out


def _named(name: str, text: str) -> bool:
    low = name.lower()
    if low in _SAME:
        return re.search(_SAME[low], text, re.I) is not None
    stem = re.escape(low[:-1] if low.endswith("s") and len(low) > 4 else low).replace(r"\-", r"[\s-]*")
    if re.search(rf"(?<![a-z]){stem}", text, re.I):
        return True
    letters = re.sub(r"[^A-Z]", "", name)
    if len(letters) >= 3 and letters == re.sub(r"[^A-Za-z]", "", name)[:len(letters)] or name.isupper() and len(letters) >= 2:
        first = [w[0].upper() for w in re.findall(r"[A-Za-z]+", text) if w.lower() not in ("of", "and", "the", "for", "in")]
        return letters in "".join(first) and len(letters) >= 3
    return False


_NO_CHOICE = re.compile(r"\bIS\s*/\s*ISO|\bISO\s*/\s*(?:IS|IEC)|\bIT\s*/\s*ITE?S|\bor\s+(?:more|above|higher|later|latest|less|better|greater|over|equivalent|its\s+equivalent|their\s+equivalent|beyond|part)\b|\band\s*/\s*or\b|M/s", re.I)


def _choice(words: str) -> int | None:
    """How many options of an entry must be shown when it is a choice ('A or B' 1, 'any two of' 2); None when it is none."""
    words = _NO_CHOICE.sub(" ", words)
    m = re.search(rf"\bany\s+({F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?:or\s+more\s+)?(?:of|from|out\s+of)\b", words, re.I)
    if m:
        return int(F.number(m[1]) or 1)
    return 1 if re.search(r"\bor\b|\beither\b|\bany\s+of\b|\w\s*/\s*[A-Za-z]|(?:19|20)\d\d\s*/", words, re.I) else None


def _options(a: int, b: int, text: str) -> list[tuple[int, int]]:
    cuts = [m.span() for m in re.finditer(r"\bor\b(?!\s+(?:more|above|higher|later|latest|less|better|greater|over|equivalent|beyond)\b)|;|\band\s+in\s+case\s+of\b|/|,(?!\d)", text[a:b], re.I)]
    out, at = [], a
    for x, y in cuts:
        out.append((at, a + x)); at = a + y
    return out + [(at, b)]


def _proof_dates(proofs: list[dict[str, Any]]) -> dict[str, list[date]]:
    """{project or client: every date its proofs state}, with the year of a CIN as its last day."""
    out: dict[str, list[date]] = {}
    for p in proofs:
        q = p["paper"].text[p["at"][0]:p["at"][1]]
        got = [d for _, _, d in F.dates(q) + F.month_years(q)] + [date(int(m[1]), 12, 31) for m in F.CIN.finditer(q)]
        stated = {d for _, _, d in F.dates(p["paper"].text)}  # a date the judge names beside the quote counts when the paper states it
        got += [d for _, _, d in F.dates(str(p.get("of") or "")) if d in stated]
        out.setdefault(_label(p), []).extend(got)
    return out


def _tax_years(text: str) -> set[int]:
    """First years of the financial years named; 'assessment year 2024-25' is the financial year 2023-24."""
    out = set()
    for a, _, y in F.years(text):
        out.add(y - 1 if re.search(r"(?:assessment\s+years?|\bA\.?\s?Y\.?)[^A-Za-z]{0,40}$", text[max(0, a - 60):a], re.I) else y)
    return out


_OF_ESTIMATE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:\([^)]{0,30}\)\s*)?of\s+(?:the\s+)?(?:total\s+)?(?:estimated|project|tender)\s+(?:project\s+|tender\s+)?(?:cost|value)", re.I)


def check_figures(fig: Figures, entries: list[dict[str, Any]], skip: list[tuple[int, int]]) -> None:
    c, bid = fig.c, fig.bid
    left_out = lambda a, b: any(x <= a and b <= y for x, y in skip)  # noqa: E731
    every = [p for e in entries for p in e["proofs"]]

    def entry_at(a: int, b: int) -> dict[str, Any] | None:
        got = [e for e in entries if any(x < b and a < y for x, y in e["spans"])]
        return min(got, key=lambda e: e["span"][1] - e["span"][0]) if got else None

    def around(a: int) -> tuple[list[dict[str, Any]], tuple[int, int]]:
        lo, hi = _sentence(c, a)
        return [p for e in entries if e["span"][0] < hi and lo < e["span"][1] for p in e["proofs"]], (lo, hi)

    def count_in(lo: int, hi: int) -> int:
        for m in re.finditer(rf"(?<![\w.,-])({F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?(?:[\w/&-]+\s+){{0,6}}?(?:{_THINGS.pattern})\b", c[lo:hi], re.I):
            n = F.number(m[1])
            if n and n == int(n) and n < 1000 and not re.search(rf"^{F.NUMBER}\s*(?:\(\s*\w+\s*\)\s*)?(?:{_UNIT_WORDS})", m[0], re.I):
                return int(n)
        return 1

    # amounts
    fig.kind = "money"
    amounts = list(F.money(c))
    for m in _OF_ESTIMATE.finditer(c):
        if fig.estimate:
            amounts.append((m.start(), m.end(), float(m[1]) / 100 * fig.estimate, "INR"))
    for a, b, asked, cur in amounts:
        if left_out(a, b):
            continue
        e, (proofs, (lo, hi)) = entry_at(a, b), around(a)
        elo, ehi = e["span"] if e else (lo, hi)
        if cur != "INR":
            fig.bad(a, b, "an amount in another currency")
            continue
        labels = sorted((m.start(), k) for k, r in _METRICS.items() for m in r.finditer(c[lo:hi]))
        before = [k for s, k in labels if s + lo <= a and s + lo >= elo] or [k for s, k in labels if s + lo > b and s + lo < ehi] or [k for s, k in labels if s + lo <= a]
        metric = before[-1] if before and [k for s, k in labels if s + lo <= a] else (before[0] if before else None)
        things = [m for m in _THINGS.finditer(c[elo:a]) if re.match(r"projects?|works?|orders?|contracts?|assignments?|engagements?", m[0], re.I)]
        if metric and not (things and metric == "profit"):
            fig.yearly(a, b, elo, ehi, asked, metric, proofs + [p for p in every if p not in proofs])
        else:
            opt = next(((x, y) for x, y in _options(elo, ehi, c) if x <= a < y), (elo, ehi)) if _choice(c[elo:ehi]) else (lo, hi)
            n = 1 if re.search(r"\b(?:one|1)\s+of\s+(?:them|which|these)", c[lo:a], re.I) else count_in(*opt)
            fig.worth(a, b, asked, n, bool(_SUM.search(c[max(lo, a - 60):a])) and not re.search(r"total\s+(?:order|contract|project)", c[max(lo, a - 60):a], re.I), proofs)
    # positive net worth, profit: every year asked
    for m in re.finditer(r"net\s*-?\s*worth|(?<!before )\bprofit(?:s|able)?\b(?!\s*(?:&|and)\s*loss)|\bPAT\b|loss-?\s?making|\bincurred\s+(?:any\s+)?loss\w*", c, re.I):
        a, b = m.span()
        lo, hi = _sentence(c, a)
        e = entry_at(a, b)
        if left_out(a, b) or not e or any(lo <= x < hi and x - b < 60 and F.money(c[x:y]) and x > a for x, y in fig.done + [(p[0], p[1]) for p in fig.problems]):
            continue
        metric = "net worth" if re.match("net", m[0], re.I) else "profit"
        if re.search(r"positive|not\s+(?:be\s+)?negative|profit|loss", c[lo:hi], re.I) and not re.search(r"certificate[^.]{0,40}$", c[max(lo, a - 40):a], re.I):
            proofs = around(a)[0]
            fig.yearly(a, b, *(e["span"] if F.years(c[slice(*e["span"])]) or _LAST_N.search(c[slice(*e["span"])]) else (lo, hi)), 0.0, metric, proofs + [p for p in every if p not in proofs])
    # percentages: only of an estimate that is known, else no calculation
    for m in re.finditer(r"\d+(?:\.\d+)?\s*(?:%|per\s*cent|percent)", c, re.I):
        if not left_out(*m.span()) and not fig.used(*m.span()):
            fig.bad(*m.span(), "a percentage code cannot calculate")
    # standards and levels
    fig.kind = "standard"
    for rx in (_STANDARD, _MORE_STANDARD):
        for m in rx.finditer(c):
            if left_out(*m.span()) or fig.used(*m.span()) or not (e := entry_at(*m.span())):
                continue
            if rx is _MORE_STANDARD and not re.search(r"\b(?:ISO|IEC|IS|BS|TL)\b", c[:m.start()], re.I):
                continue
            texts = [p["paper"].text for p in e["proofs"]]
            found = [t for t in texts if re.search(rf"(?<!\d){re.escape(m['n'])}(?!\d)", t)]
            if not found:
                fig.bad(*m.span(), f"no quoted paper names {m[0]}")
                continue
            have = [int(v) for t in found for v in re.findall(rf"(?<!\d){re.escape(m['n'])}\s*[:\-]\s*((?:19|20)\d\d)", t)]
            if m["v"] and have and max(have) < int(m["v"]):
                fig.bad(*m.span(), f"the paper shows the version of {max(have)}")
            else:
                fig.ok(*m.span())
    for m in _LEVEL.finditer(c):
        if left_out(*m.span()) or not (e := entry_at(*m.span())):
            continue
        n = _ROMAN.get(m["n"].upper()) or int(m["n"])
        have = [_ROMAN.get(x["n"].upper()) or int(x["n"]) for p in e["proofs"] for x in _LEVEL.finditer(p["paper"].text) if x["n"].isdigit() or x["n"].isupper()]
        fig.ok(*m.span()) if have and max(have) >= n else fig.bad(*m.span(), f"no quoted paper shows level {n} or higher")
    # periods
    fig.kind = "period"
    for m in sorted([*_LAST_N.finditer(c), *_LAST_N2.finditer(c), *_SPAN.finditer(c), *_DECADE.finditer(c)], key=lambda m: (m.start(), -m.end())):
        a, b = m.span()
        if left_out(a, b) or fig.used(a, b) or not (e := entry_at(a, b)):
            continue
        n = 10 if "n" not in m.groupdict() else int(F.number(m["n"]) or 0)
        if re.search(r"\b(?:all|these|said|above|those)\s+(?:the\s+)?$", c[max(0, a - 12):a], re.I) and any(k == "period" or k == "money" for k in fig.kinds.values()):
            fig.ok(a, b)  # 'in all three years': the years named before it
            continue
        months = "u" in m.groupdict() and m["u"].lower().startswith("month")
        proofs, (lo, hi) = around(a)
        elo, ehi = e["span"]
        ref = fig.reference(lo, hi)
        window = m.re in (_LAST_N, _LAST_N2)
        breaks = [x.end() for x in re.finditer(r";|\band\s+(?:should|must|shall|have|has|having|be)\b|\bwith\b", c[lo:a], re.I)]
        near = c[max([lo, a - 90] + [lo + x for x in breaks[-1:]]):min(hi, b + 60)]
        if not ref or not n:
            fig.bad(a, b, "the period could not be calculated")
            continue
        if re.search(r"\bvalid", c[max(lo, a - 40):b + 40], re.I) and not window:
            ends = [d for p in e["proofs"] for d in [x for _, _, x in F.dates(p["paper"].text[p["at"][0]:p["at"][1]])]]
            fig.ok(a, b) if ends and F.back(max(ends), n, months) >= ref else fig.bad(a, b, "no quoted validity runs that long")
            continue
        if _RETURNS.search(c[max(lo, a - 90):min(hi, b + 40)]) and not _AGE.search(near):
            years, places = fig.asked_years(lo, hi)
            assess = re.search(r"assessment\s+years?", c[lo:hi], re.I)
            years = [y - 1 for y in years] if assess and F.years(c[lo:hi]) else years
            have = set().union(*[_tax_years(p["paper"].text[p["at"][0]:p["at"][1]] + " ") for p in proofs] or [set()])
            if years and set(years) <= have:
                fig.ok(a, b)
                for x in places:
                    fig.ok(*x)
            else:
                fig.bad(a, b, "no quoted paper for each of these years")
            continue
        trade = _TRADE.search(near)  # the age of the company never shows years in a line of work
        usable = lambda ps: [p for p in ps if not trade or p["paper"].kind == "work"]  # noqa: E731
        by = _proof_dates(usable(e["proofs"]))
        if not any(by.values()):
            by = _proof_dates(usable(proofs))
        days = [d for ds in by.values() for d in ds if d <= (bid or ref)]
        age = _AGE.search(near)
        if age and window and re.search(r"\b(?:in|during|within|over|preceding|under)\s+(?:the\s+)?(?:immediately\s+)?$", c[max(lo, a - 28):a], re.I):
            # 'completed similar works during the last 7 years' is a time to fall in; 'in business for / during the last 3 years' one to fill
            age = re.search(r"existence|\bbusiness\b|\boperat|continuous|\bheld\b|holding|engaged", near, re.I)
        elif age and window and re.search(r"\b(?:completed|executed|implemented|received|undertaken|delivered)\b", near, re.I) and not re.search(r"\bfor\s+(?:the\s+)?$|\bsince\s+$", c[max(lo, a - 12):a], re.I):
            age = re.search(r"\bexperience\b|existence|\bbusiness\b|\boperat", near, re.I)
        if age:
            most = _AT_MOST.search(c[max(lo, a - 30):a])
            if not days:
                fig.bad(a, b, "no date is quoted from which the years can be counted")
            elif (F.back(ref, n, months) <= min(days)) if most else (min(days) <= F.back(ref, n, months)):
                fig.ok(a, b)
            else:
                fig.bad(a, b, f"the earliest date quoted is {min(days):%d.%m.%Y}, that is not {'within' if most else 'reaching'} {m[0]}")
        elif window:
            start = date(F.last_years(ref, n)[0], 4, 1) if re.search(r"financial|FY|F\.\s?Y", m[0], re.I) else F.back(ref, n, months)
            inside = [k for k, ds in by.items() if any(start <= d <= ref for d in ds)]
            if re.search(r"\b(?:each|every)\b", c[max(lo, a - 40):a], re.I) or re.search(r"every\s+year", c[lo:hi], re.I):
                want = set(F.last_years(ref, n))
                have = {d.year - (d.month < 4) for ds in by.values() for d in ds}
                fig.ok(a, b) if want <= have else fig.bad(a, b, "not shown for each of these years")
            elif len(inside) >= min(count_in(lo, hi), 1000):
                fig.ok(a, b)
            else:
                fig.bad(a, b, f"{len(inside)} different project(s) with a quoted date from {start:%d.%m.%Y} to {ref:%d.%m.%Y}")
        else:
            unit = r"months?" if months else r"(?:years?|yrs?)"
            said = [F.number(x[1]) or 0 for p in e["proofs"] for x in re.finditer(rf"({F.NUMBER})\s*(?:\(\s*\w+\s*\)\s*)?{unit}", p["paper"].text[p["at"][0]:p["at"][1]], re.I)]
            fig.ok(a, b) if said and max(said) >= n else fig.bad(a, b, "no quoted paper states this period")
    # financial years and days that no calculation used
    for a, b, y in F.years(c):
        if left_out(a, b) or fig.used(a, b) or not (e := entry_at(a, b)):
            continue
        lo, hi = _sentence(c, a)
        if re.search(r"\b(?:as\s+(?:on|of|at)|ending(?:\s+on)?|ended(?:\s+on)?)\W*(?:the\s+)?$", c[max(0, a - 24):a], re.I):
            fig.ok(a, b)
            continue
        asked = {y - 1 if re.search(r"assessment", c[lo:hi], re.I) else y}
        have = set().union(*[_tax_years(p["paper"].text[p["at"][0]:p["at"][1]] + " ") for p in around(a)[0]] or [set()])
        have |= {d.year - (d.month < 4) for ds in _proof_dates(e["proofs"]).values() for d in ds} if not _RETURNS.search(c[lo:hi]) else set()
        fig.ok(a, b) if asked <= have else fig.bad(a, b, "nothing quoted for this year")
    whole = F.dates(c)
    for i, (a, b, d) in enumerate(whole + F.month_years(c)):
        if left_out(a, b) or fig.used(a, b) or not (e := entry_at(a, b)):
            continue
        head = c[max(0, a - 40):a]
        days = [x for ds in _proof_dates(e["proofs"]).values() for x in ds]
        if re.search(r"\b(?:as\s+(?:on|of|at)|ending(?:\s+on)?|ended(?:\s+on)?)\W*(?:the\s+|date\s+)*$", head, re.I):
            fig.ok(a, b)
        elif re.search(r"\b(?:on\s+or\s+after|after|since|from|between|w\.?e\.?f\.?)\W*$|\(\s*$", head, re.I):
            end = next((x for p, _, x in whole if p > b and re.fullmatch(r"\W*(?:and|to|till)\W*", c[b:p], re.I)), bid)
            fig.ok(a, b) if any(d <= x <= (end or x) for x in days) else fig.bad(a, b, "no quoted date falls in this time")
        elif re.search(r"\b(?:on\s+or\s+before|before|by|till|until|up\s*to|and|to|prior\s+to)\W*$", head, re.I):
            fig.ok(a, b) if any(x <= d for x in days) else fig.bad(a, b, "no quoted date falls before this day")
        else:
            fig.bad(a, b, "a date code cannot place")
    # numbers of things and people; what is left was read by nobody
    fig.kind = "count"
    for m in re.finditer(rf"(?<![\w₹])(?:{F.NUMBER})(?![\w%])", c, re.I):
        a, b = m.span()
        n = F.number(m[0])
        if left_out(a, b) or fig.used(a, b) or n is None or not (e := entry_at(a, b)):
            continue
        head, tail = c[max(0, a - 40):a], c[b:b + 70]
        if _REFERENCE.search(head) or re.match(r"\s*[.)]\s", tail) and n < 30 and re.search(r"(?:^|[\s(:;,•])$", head) or \
                (1850 < n < 2100 and re.search(r"\bAct\b", c[max(0, a - 60):a] + tail[:12])):
            continue
        prev = re.search(rf"({F.NUMBER})\s*\(\s*$", head, re.I)
        if prev and F.number(prev[1]) in (n, None) or re.search(rf"^\s*\(?\s*$", head[-2:]) and prev:
            fig.ok(a, b)  # 'three (3)'
            continue
        word = m[0].lower()
        if word in ("one", "single", "both", "1") and not re.search(r"^\s*(?:\(\s*\w+\s*\)\s*)?(?:[\w/&-]+\s+){0,5}?" + f"(?:{_STAFF.pattern})", tail, re.I):
            if e["proofs"]:
                fig.ok(a, b)
            continue
        if re.search(r"\bany\s*$", head, re.I) and re.match(r"\s*(?:\(\s*\w+\s*\)\s*)?(?:or\s+more\s+)?(?:of|from|out)\b", tail, re.I):
            continue  # how many options of a choice: counted with the choice
        noun = re.match(rf"\s*\+?\s*(?:\(\s*\w+\s*\)\s*)?(?:nos?\.?\s+)?(?:[\w/&,()-]+\s+){{0,7}}?(?P<staff>{_STAFF.pattern})\b|", tail, re.I)
        thing = re.match(rf"\s*\+?\s*(?:\(\s*\w+\s*\)\s*)?(?:nos?\.?\s+)?(?:[\w/&,()-]+\s+){{0,7}}?(?P<t>{_THINGS.pattern})\b", tail, re.I)
        if noun and noun["staff"] and not (thing and thing.end("t") < noun.end("staff")):
            have = [F.number(x) or 0 for p in e["proofs"] for x in _PEOPLE.findall(p["paper"].text[p["at"][0]:p["at"][1]])]
            texts = " ".join(p["paper"].text[p["at"][0]:p["at"][1]] for p in e["proofs"])
            role = [w for w in re.findall(r"[A-Za-z]{3,}", tail[:noun.start("staff")]) if w.lower() not in _ANY_ROLE] if not _choice(tail[:noun.end("staff") + 25]) else []
            other = [w for w in role if not _named(w, texts)]
            if other:
                fig.bad(a, b, f"the quoted number is not one of '{' '.join(role)}'")
            else:
                fig.ok(a, b) if have and max(have) >= n else fig.bad(a, b, f"no quoted number of {noun['staff']} reaches {n:g}")
        elif thing or re.match(r"\s*(?:\)|$|\W)", tail):
            if thing and re.match(r"users?|modules?|branches|sites?|locations?", thing["t"], re.I):
                have = [F.number(x) or 0 for p in e["proofs"] for x in re.findall(r"(?<![\d./-])\d[\d,]*(?![\d/]|[.-]\d)", p["paper"].text[p["at"][0]:p["at"][1]])]
                fig.ok(a, b) if have and max(have) >= n else fig.bad(a, b, f"no quoted number of {thing['t']} reaches {n:g}")
                continue
            by_client = thing and _CLIENT_NOUN.match(thing["t"])
            labels = {str(p["paper"].client or _label(p)).lower() if by_client else _label(p) for p in e["proofs"]}
            fig.ok(a, b) if len(labels) >= n else fig.bad(a, b, f"{len(labels)} different one(s) quoted, {n:g} asked")
        else:
            fig.bad(a, b, "a number code cannot place")


_UNIT_WORDS = r"crores?|crs?\b|lakhs?|lacs?|million|mn|billion|years?|yrs?|months?|FYs?|financial|%"


# ---------------------------------------------------------------- the decision

_ASIDE = re.compile(r"\bin\s+case\s+(?:of|the)\b|\bif\s+any\b|\b(?:if|where(?:ver)?|as)\s+applicable\b|for\s+the\s+purposes?\s+of|\b(?:be|is|are)\s+(?:also\s+)?(?:considered|treated|calculated|counted|reckoned)\b|"
                    r"\bexplanation\b|^\W*note\b|\bi\.\s?e\.|sole[\s-]*bidder\s+basis", re.I)
_DEMAND = re.compile(r"\b(?:bidder|agency|firm|company|tenderer|vendor|he|it)\s+(?:should|must|shall|has\s+to|needs?\s+to|is\s+required\s+to)\s+(?:also\s+)?(?:be|have|possess|hold|own|meet|demonstrate)\b", re.I)


def _is_aside(e: dict[str, Any], condition: str) -> bool:
    """The judge calls a clause a mere rule of counting: believed only when its words say so and ask nothing of the bidder."""
    text = condition[e["span"][0]:e["span"][1]]
    return e["shown"] == "rule" and _ASIDE.search(text) is not None and not _DEMAND.search(text)


def _join_choice(entries: list[dict[str, Any]], tokens: list[tuple[str, int, int]], condition: str) -> None:
    """Options the judge listed one by one ('LLP', 'PSU') are one choice when only 'or', '/' and commas stand between them."""
    order = sorted((e for e in entries if e["at"]), key=lambda e: min(e["at"]))
    i = 0
    while i < len(order):
        chain, seen_or = [order[i]], False
        while i + 1 < len(order):
            gap = condition[tokens[max(chain[-1]["at"])][2]:tokens[min(order[i + 1]["at"])][1]]
            if not re.fullmatch(r"[\s,;/()•]*(?:(?:or|either)\b[\s,;/()•]*(?:(?:an?|the)\s+)?)?(?:\(?\w{1,2}[).]\s*)?", gap, re.I):
                break
            seen_or = seen_or or bool(re.search(r"\bor\b|/", gap, re.I))
            i += 1
            chain.append(order[i])
        i += 1
        if len(chain) > 1 and seen_or and not re.match(r"(?:equivalent|similar|their|better|higher|latest)", " ".join(t[0] for t in [tokens[min(chain[-1]["at"])]]), re.I):
            for e in chain:
                e["choice_of"] = chain


def verify(condition: str, answer: Any, papers: list[Paper], bid: date | None, proof_asked: str = "", estimate: float | None = None) -> dict[str, Any]:
    """Code's own check of the judge's list. {'unshown': [(words, why)], 'hand_in': [...], 'spans_ok': figures that code calculated}."""
    tokens = _toks(condition)
    away = hand_in(condition, proof_asked)
    asked = answer.get("asked") if isinstance(answer, dict) else None
    out: dict[str, Any] = {"unshown": [], "hand_in": [], "spans_ok": [], "entries": []}
    if not tokens or not isinstance(asked, list) or not asked:
        out["unshown"].append((condition, "the second judge gave no readable answer"))
        return out
    entries, covered = [], set()
    for x in asked:
        if not isinstance(x, dict) or not str(x.get("words") or "").strip():
            out["unshown"].append((condition, "an entry of the second judge could not be read"))
            continue
        words = str(x["words"])
        at = _find(words, tokens, covered | away) or _spread(words, condition, tokens, covered | away)
        if at and set(at) <= away and (main := _find(words, [t if i not in away else ("", *t[1:]) for i, t in enumerate(tokens)])):
            at = main  # the same words again: they belong to the condition, not to the papers to hand in
        if at is None:
            if proof_asked and _find(words, _toks(proof_asked)):
                out["hand_in"].append(words)  # taken from the list of papers to hand in, which is not in the condition itself
                continue
            out["unshown"].append((words, "these words do not stand in the condition"))
            continue
        covered |= set(at)
        e = {"words": words, "at": set(at), "span": (tokens[min(at)][1], tokens[max(at)][2]), "shown": str(x.get("shown") or "").strip().lower(),
             "missing": str(x.get("missing") or ""), "proofs": [], "refused": []}
        e["span"] = (tokens[min(at)][1], tokens[max(at)][2])
        e["spans"] = [(tokens[i][1], tokens[i][2]) for i in at]
        for p in x.get("proof") or []:
            if isinstance(p, dict):
                p = [p.get("paper"), p.get("quote"), p.get("of")]
            if not isinstance(p, list) or len(p) < 2:
                continue
            quote = str(p[1] or "")
            n = int(p[0]) if str(p[0]).strip().isdigit() else 0
            first = [q for q in papers if q.n == n] + [q for q in papers if q.n != n]
            hit = next(((q, at2) for q in first if (at2 := q.quote(quote))), None)
            if not hit:
                e["refused"].append(f"'{quote[:80]}' does not stand in the paper")
                continue
            why = hit[0].of_somebody_else()
            why = f"the paper is of {why}, not of the bidder" if why else hit[0].dead(bid)
            if why:
                e["refused"].append(why)
                continue
            e["proofs"].append({"paper": hit[0], "at": hit[1], "of": (p[2] if len(p) > 2 else "") or ""})
        entries.append(e)
    _join_choice(entries, tokens, condition)
    skip = []
    for e in entries:
        e["hand_in"] = bool(away) and e["at"] <= away
        if e["hand_in"]:
            if e["shown"] != "yes" or not e["proofs"]:
                out["hand_in"].append(e["words"])
    for i in away:
        skip.append((tokens[i][1], tokens[i][2]))
    for e in entries:
        if not e["hand_in"] and _is_aside(e, condition):
            e["hand_in"] = True
            away = away | e["at"]
            skip += e["spans"]
    for m in re.finditer(r"\bfor\s+the\s+purposes?\s+of\s+(?:arriving\s+at|calculat\w+|comput\w+|determin\w+)[^,;.]*", condition, re.I):
        away = away | {i for i, t in enumerate(tokens) if m.start() <= t[1] < m.end()}  # says how to count, asks nothing
    out["away"] = away
    skip = _merge(skip, condition)
    shown = lambda e: e["shown"] == "yes" and bool(e["proofs"])  # noqa: E731
    for e in entries:
        chain = e.get("choice_of")
        if all(tokens[i][0] in _FREE and tokens[i][0] not in _TIGHT for i in e["at"]):
            continue  # 'minimum requirement' asks nothing
        if e["hand_in"] or shown(e) or (chain and any(shown(x) for x in chain)):
            continue
        out["unshown"].append((e["words"], e["missing"] or "; ".join(e["refused"][:2]) or "no quoted words show it"))
    # names
    for e in entries:
        if e["hand_in"] or not shown(e):
            continue
        texts = " ".join(p["paper"].type + " " + p["paper"].text for p in e["proofs"])
        names = list(dict.fromkeys(_names(e["words"])))
        missing = [n for n in names if not _named(n, texts)]
        if _choice(e["words"]) or e.get("choice_of"):  # one option is enough: any short form of the entry that a paper names
            missing = [] if any(_named(w, texts) for w in re.findall(r"\b[A-Z][A-Za-z]*[A-Z][A-Za-z]*\b", e["words"])) else missing
        if missing:
            out["unshown"].append((", ".join(missing), "no quoted paper names it"))
    # figures
    fig = Figures(condition, bid, estimate)
    fig.papers = [q for q in papers if not q.of_somebody_else() and not q.dead(bid)]
    check_figures(fig, [e for e in entries if not e["hand_in"]], skip)
    for e in entries:  # a choice is met by one option whose own figures all hold; it excuses only the same kinds of figures in the others
        group = e.get("choice_of") or [e]
        lo, hi = min(x["span"][0] for x in group), max(x["span"][1] for x in group)
        need = _choice(condition[lo:hi]) or (1 if e.get("choice_of") else 0)
        if not need:
            continue
        options = [(a, b) for a, b in _options(lo, hi, condition) if b > a]
        inside = lambda o, x: o[0] <= x[0] < o[1]  # noqa: E731
        fine = [{fig.kinds[x[0], x[1]] for x in fig.done if inside(o, x)} for o in options if not any(inside(o, x) for x in fig.problems)]
        fine = [k for k in fine if k]
        if len(fine) < need:
            continue
        good = [o for o in options if not any(inside(o, x) for x in fig.problems) and any(inside(o, x) for x in fig.done)]
        for o in options:
            own = [x for x in fig.problems if inside(o, x)]
            kinds = {fig.kinds[x[0], x[1]] for x in own}
            if own and any(kinds <= {fig.kinds[x[0], x[1]] for x in fig.done if inside(g, x)} and
                           _either(condition[min(g[0], o[0]):max(g[1], o[1])], condition[min(g[1], o[1]):max(g[0], o[0])]) for g in good):
                fig.problems = [x for x in fig.problems if x not in own]
    # every restricting word is accounted for
    def mark(i: int) -> bool:  # '(a)', '2.', 'Sr. No. 1.1': the numbering of a list restricts nothing
        head, tail = condition[:tokens[i][1]], condition[tokens[i][2]:]
        if re.fullmatch(r"\s*(?:[\w&/'’-]+\s+){0,4}", head) and re.match(r"(?:\s+[\w&/'’-]+){0,4}\s*:", tail):
            return True  # the row's own heading: 'Commercial Compliance: ...'
        if tokens[i][0].isdigit() and re.search(r"\b(?:clause|annexures?|section|para|appendix|schedule|form)\s*(?:no\.?\s*)?[\d.]*$", head, re.I):
            return True  # 'subject to Clause 2.2'
        if tokens[i][0] == "no":
            return re.match(r"\s*[.:]|\s*\d", tail) is not None
        return re.fullmatch(r"\d{1,2}|[ivx]+|[a-h]", tokens[i][0]) is not None and re.match(r"\s*[.)](?!\d)", tail) is not None and re.search(r"(?:^|[\s(:;,.•])$", head) is not None

    def noun(i: int) -> bool:  # 'ISO 9001 and ISO 27001 certifications': the word for what the names before it are
        if tokens[i][0] == "same":  # 'and the same shall be certified': points back, unlike 'the same client'
            return i + 1 < len(tokens) and tokens[i + 1][0] in ("shall", "should", "must", "will", "has", "is", "may")
        return tokens[i][0] in ("certification", "certifications", "certificate", "certificates") and bool({i - 1, i - 2} & covered)

    role = {i for m in _ROLE.finditer(condition) for i, t in enumerate(tokens) if m.start() <= t[1] < m.end() and t[0] not in ("a", "an", "the", "of")}
    gone = [i for i, t in enumerate(tokens) if not mark(i) and not noun(i) and not any(a <= t[1] < b for a, b in fig.done) and i not in covered and i not in away and (t[0] in _TIGHT or t[0] not in _FREE or i in role)]
    solid = set().union(*[e["at"] for e in entries if shown(e)] or [set()])
    calculated = {tokens[i][0] for a, b in fig.done for i in range(len(tokens)) if a <= tokens[i][1] < b}
    for group, at in _groups(gone, tokens, condition):
        words = [tokens[i][0] for i in at]
        again = _find(group, [t if i in solid else ("", *t[1:]) for i, t in enumerate(tokens)])  # said twice, and shown where it is accounted for
        if again or (not {"and", "with", "not"} & {tokens[i][0] for i in range(at[0], at[-1] + 1)} and _is_option(at, solid, tokens, condition)):
            continue
        if set(words) <= {"every", "each", "all", "financial", "year", "years", "fy", "respective"} and calculated and not re.search(r"\baverage\b|\bany\b", condition, re.I):
            continue  # 'every year': the calculation took every year asked
        if set(words) <= {"financial", "year", "years", "fy", "respective"} and calculated:
            continue
        out["unshown"].append((group, "nobody accounted for these words"))
    # an entry that is nothing but a figure or a period, with quoted words that count: the calculation decides, not the judge's opinion of it
    for e in entries:
        if e["shown"] != "yes" and e["proofs"] and not e["hand_in"]:
            sums = re.search(r"\b(?:less\s+than|below|lower\s+than|short\s+of|not\s+reach|does\s+not\s+meet)\b[^A-Za-z]{0,6}(?:the\s+)?(?:Rs|INR|₹|required|\d)", e["missing"], re.I)
            plain = {"average", "annual", "turnover", "net", "worth", "networth", "profit", "positive"} if sums else set()  # its only reason is a sum, and sums are code's
            rest = [i for i in e["at"] if tokens[i][0] not in _FREE | plain and not any(a <= tokens[i][1] < b for a, b in fig.done)]
            if not rest and any(a <= tokens[i][1] < b for i in e["at"] for a, b in fig.done):
                out["unshown"] = [x for x in out["unshown"] if x[0] != e["words"]]
    out["unshown"] += [(condition[a:b], why) for a, b, why in fig.problems]
    out["spans_ok"], out["entries"] = fig.done, entries
    return out


def _merge(spans: list[tuple[int, int]], text: str) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(spans):
        if out and not re.search(r"[A-Za-z0-9]", text[out[-1][1]:a]):
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _is_option(at: list[int], solid: set[int], tokens: list[tuple[str, int, int]], text: str) -> bool:
    """Words nobody accounts for are an option not needed when 'or' or '/' joins them to one that is shown: 'partnership / LLP / company'."""
    joint = r"[\s,;()]*(?:/|\bor\b)[\s,;()/]*(?:(?:an?|the|any)\s+)?"
    first, last = at[0], at[-1]
    while first - 1 >= 0 and first - 1 not in solid and tokens[first - 1][0] in _FREE and re.fullmatch(joint, text[tokens[first - 1][2]:tokens[first][1]], re.I):
        first -= 1  # 'firm / company / LLP': over the general words of the same chain
    return (first - 1 in solid and re.fullmatch(joint, text[tokens[first - 1][2]:tokens[first][1]], re.I) is not None or
            last + 1 in solid and re.fullmatch(joint, text[tokens[last][2]:tokens[last + 1][1]], re.I) is not None)


def _groups(at: list[int], tokens: list[tuple[str, int, int]], text: str) -> list[tuple[str, list[int]]]:
    out: list[list[int]] = []
    for i in at:
        if out and i - out[-1][-1] <= 2:
            out[-1].append(i)
        else:
            out.append([i])
    return [(text[tokens[g[0]][1]:tokens[g[-1]][2]], g) for g in out]


_WHO = {"bidder", "bidders", "tenderer", "agency", "firm", "company", "vendor", "applicant", "provider", "he", "own", "its", "itself"}


def _beside(word: str, proof: dict[str, Any]) -> bool:
    """A word stands in the lines round a quoted proof (endings aside: 'implementation', 'implemented')."""
    a, b = proof["at"]
    near = proof["paper"].text[max(0, a - 200):b + 200]
    stem = word if len(word) < 7 else word[:max(6, len(word) - 4)]
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(stem)}{'' if len(word) >= 7 else '(?:s|es)?(?![A-Za-z0-9])'}", near, re.I) is not None


def objection(condition: str, answer: Any, checked: dict[str, Any], proof_asked: str = "") -> tuple[str, str] | None:
    """The second question's reason to reject, unless it only names papers to hand in or figures that code itself found satisfied."""
    if not isinstance(answer, dict) or str(answer.get("reject") or "").strip().lower() not in ("yes", "no"):
        return condition, "the question for a reason to reject gave no readable answer"
    words = str(answer.get("words") or "").strip()
    if str(answer["reject"]).strip().lower() == "no" and not words:
        return None
    tokens, away = _toks(condition), checked.get("away") or hand_in(condition, proof_asked)
    at = _find(words, tokens) if words else None
    if at is None and words and proof_asked and _find(words, _toks(proof_asked)):
        return None
    proofs = [p for e in checked["entries"] if e["shown"] == "yes" for p in e["proofs"]]
    if at is None and re.fullmatch(r"\W*(?:CIN|PAN|GSTIN)?\W*[A-Z0-9]{10,21}\W*", words, re.I) and proofs and all(p["paper"].names_bidder() for p in proofs):
        return None  # a number of the company: listed later, its CIN begins with L instead of U; every paper names the bidder
    if at:
        rest = [i for i in at if i not in away and (tokens[i][0] in _TIGHT or tokens[i][0] not in _FREE)]
        figures = [i for i in rest if any(a <= tokens[i][1] < b for a, b in checked["spans_ok"])]
        plain = {"average", "annual", "turnover", "net", "worth", "years", "year", "financial", "last", "period", "during", "experience", "existence", "each", "all", "every", "positive", "making", "since", "date", "submission", "respective"}
        if any(F.CIN.search(p["paper"].text) or p["paper"].kind == "founding" for e in checked["entries"] for p in e["proofs"]):
            plain |= {"registered", "incorporated", "companies", "act", "1956", "2013", "1913", "indian"}  # a company of the older Act is one of the newer Act
        counted = lambda i: tokens[i][0] in plain or bool(figures) and re.fullmatch(_THINGS.pattern, tokens[i][0], re.I) is not None  # noqa: E731
        if not rest and not set(at) & away and any(tokens[i][0] in _WHO for i in at):
            return words, str(answer.get("reason") or "")[:300]  # 'the bidder': the paper is somebody else's
        if not rest or figures and all(i in figures or counted(i) for i in rest):
            return None
        # a reason has to name something that is really not shown: when every restricting word it names stands beside one quoted proof, it names nothing
        open_words = {tokens[i][0] for i in rest if i not in figures}
        if not open_words & _TIGHT and any(e["proofs"] and all(w in plain or any(_beside(w, p) for p in e["proofs"]) for w in open_words)
                                                  for e in checked["entries"] if e["shown"] == "yes"):
            return None
    return words or "(no words named)", str(answer.get("reason") or "")[:300]


def decide(condition: str, listed: Any, rejected: Any, papers: list[Paper], bid: date | None, proof_asked: str = "", estimate: float | None = None) -> dict[str, Any]:
    checked = verify(condition, listed, papers, bid, proof_asked, estimate)
    against = objection(condition, rejected, checked, proof_asked)
    unshown = checked["unshown"] + ([against] if against else [])
    return {"stands": not unshown, "unshown": unshown, "hand_in": checked["hand_in"], "list_unshown": checked["unshown"], "objection": against}


# ---------------------------------------------------------------- one row

def _readable_list(answer: Any) -> bool:
    asked = answer.get("asked") if isinstance(answer, dict) else None
    return isinstance(asked, list) and bool(asked) and all(isinstance(x, dict) and str(x.get("words") or "").strip() for x in asked)


def _readable_reason(answer: Any) -> bool:
    return isinstance(answer, dict) and str(answer.get("reject") or "").strip().lower() in ("yes", "no")


def may_stand(llm: Any, condition: str, papers: list[dict[str, Any]], bid: date | None, bidder: dict[str, Any] | None, *, proof_asked: str = "",
              estimate: float | None = None, section: str | None = None) -> dict[str, Any]:
    """{'stands', 'unshown': [(words, why)], 'error', 'hand_in', 'calls'}. Fails closed: no model, no readable answer or an error = the Meets does not
    stand, and ``error`` says so: the row has to be run again. 'unshown' then stays empty, so that nobody reads a failure as 'not shown'.
    The second question is asked only when the first leaves nothing open. Nothing is written anywhere: no log, no cache, no prompt."""
    out: dict[str, Any] = {"stands": False, "without_objection": False, "unshown": [], "error": None, "hand_in": [], "calls": 0, "list_calls": 0}
    if not getattr(llm, "enabled", False):
        return {**out, "error": "no model available"}
    mine = lambda: sum(1 for c in getattr(llm, "calls", None) or [] if not isinstance(c, dict) or  # noqa: E731 - rows may share one gateway
                       c.get("section") == section and str(c.get("purpose") or "").startswith("qualify_proof_"))
    before = mine()

    def ask(purpose: str, system: str, user: str, limit: int) -> Any:
        out["calls"] += 1
        got = llm.json_call(purpose, system, user, model=llm.judge_model, max_tokens=limit, section=section)
        out["calls"] = max(out["calls"], mine() - before)  # the gateway's own count: a repeated question counts too
        return got

    def failed(what: str, answer: Any) -> str:
        last = next((e for e in reversed(getattr(llm, "errors", None) or []) if e.get("section") == section), None) if answer is None else None
        return f"{what}: {last['code'] if last and last.get('code') else 'no answer' if answer is None else 'unreadable answer'}"

    try:
        shown = shown_papers(papers)
        read = [Paper(s, r, bidder, condition) for s, r in zip(shown, papers)]
        user = message(condition, bid, bidder_line(bidder), shown, f"Rs {estimate:,.0f}" if estimate else None)
        listed = ask("proof_list", LIST_SYSTEM, user, 4000)
        out["list_calls"] = out["calls"]
        if not _readable_list(listed):
            return {**out, "error": failed("list of what is asked", listed)}
        checked = verify(condition, listed, read, bid, proof_asked, estimate)
        out["hand_in"] = checked["hand_in"]
        if checked["unshown"]:
            return {**out, "unshown": checked["unshown"]}
        out["without_objection"] = True
        rejected = ask("proof_reject", REJECT_SYSTEM, user, 600)
        if not _readable_reason(rejected):
            return {**out, "error": failed("question for a reason to reject", rejected)}
        against = objection(condition, rejected, checked, proof_asked)
        return {**out, "stands": against is None, "unshown": [against] if against else []}
    except Exception as error:  # noqa: BLE001 - whatever goes wrong, the Meets does not stand
        return {**out, "error": f"the check stopped: {type(error).__name__}"}


def judge(case: dict[str, Any], llm: Any = None) -> dict[str, Any]:
    """One row in the arena's format. The app's own answer (case['row']) and the facts it took from the quotes are never read.
    ``error`` (run the row again) and ``not_shown`` (these words are not proven) never come together; a no without an error always names words."""
    import time

    from .llm import QualifyLLM

    started, own = time.monotonic(), llm is None
    condition = str(case.get("condition") or "")
    try:
        llm = llm or QualifyLLM()
        day = str(case.get("bid_date") or "")[:10]
        amounts = F.money(str((case.get("tender") or {}).get("estimated_value") or ""))
        if not condition.strip():
            raise ValueError("no condition")
        got = may_stand(llm, condition, papers_of(case), date.fromisoformat(day) if day else None, case.get("bidder"), proof_asked=str(case.get("proof_asked") or ""),
                        estimate=amounts[0][2] if amounts and amounts[0][3] == "INR" else None, section=str(case.get("id") or "") or None)
    except Exception as error:  # noqa: BLE001
        got = {"stands": False, "unshown": [], "error": f"the check stopped: {type(error).__name__}", "calls": 0}
    finally:
        if own and llm is not None:
            llm.close()
    return {"stands": got["stands"], "not_shown": [str(w).strip() or condition for w, _ in got["unshown"]], "why": [y for _, y in got["unshown"]], "error": got["error"],
            "seconds": round(time.monotonic() - started, 2), "model_calls": got["calls"],
            "remark": {"stands": bool(got.get("without_objection")), "model_calls": int(got.get("list_calls") or 0)}}  # a remark beside the answer, never the answer


def winner(ctx: Any, case: dict[str, Any]) -> dict[str, Any]:
    """The same for the matcher (stand.WINNER): with the model of the run."""
    return judge(case, ctx.llm)
