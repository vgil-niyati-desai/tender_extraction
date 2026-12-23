"""A quote whose ordinary words the scan garbled ('Hosting o/ ihe overall solution' for 'Hosting of the overall solution').

The model often writes a badly scanned sentence cleanly, and the exact check then drops a true quote. This check accepts
it only when ALL of this holds:
  * it is one contiguous span of the page the quote names, with at least 90% of the quote's characters in order;
  * every figure, date, reference number, name, acronym and negation of the quote stands there letter for letter
    (only spaces between letters may be lost), and the span holds no negation and no larger figure the quote leaves out;
  * every other word stands at its own place in the span, letter for letter; scraps the scan put between words are passed
    over. A changed letter (two in a long word) is allowed only where the page's own word is no real word: 'applicutions'
    is a misread 'applications', but 'testing' is never a misread 'hosting'.
What is kept is always the page's own text of the span, never the model's wording. When only a protected word is garbled on the
page, the result says so: the fact it carries cannot be read here.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

MIN_CHARS, MIN_DENSITY, MIN_LENGTH = 0.90, 0.85, 25
_NEGATIONS = {"not", "no", "non", "nor", "never", "except", "without", "excluding", "neither", "cannot", "unless"}
# scan readings of a negation: a leftover word like this may be a 'not' the quote dropped
_NEGATION_LIKE = re.compile(r"n[o0cae][tlfi1r]|n0|[hm]ot|w[il1][tl]h[o0]u[tl]|exc[ec]p[tl]", re.I)
_SMALL = set("the of and for in on to a an is by at with as or be from this that are has have its all".split())
_WORD = re.compile(r"[^\W_]+(?:[.,/:\-][^\W_]+)*")
_FIGURE = re.compile(r"\d[\d.,/\-]*\d|\d")


def _flat(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


# 'Work Order No. 45', 'P.O. No: 7', 'order no NWB/114': a number label, not a negation
_NUMBER_LABEL = re.compile(r"\bno\b(?=\s*[.:,;/\-]|\s+of\b|\s+[\w/().\-]*\d)", re.I)


def negations(text: str) -> list[str]:
    """The negations a text holds, in alphabetical order ('No.' before a number is a label)."""
    return sorted(w for w in re.findall(r"[a-z]+", _NUMBER_LABEL.sub(" ", text or "").lower()) if w in _NEGATIONS)


def contradicts(claim: str, quote: str) -> bool:
    """A summary that says the opposite of its quote: it holds a negation the quote does not have, or it claims, without a
    negation, what the quote negates ('operates the call centre' of 'shall not operate the call centre'). A negation the
    summary merely leaves out ('... without extra cost') contradicts nothing."""
    plain = re.sub(r"\bexclusives?\s+of\b", "excluding", quote or "", flags=re.I)
    if negations(claim):
        return not negations(plain)
    said = [w for w in re.findall(r"[a-z]{4,}", (claim or "").lower())]
    text = _NUMBER_LABEL.sub(" ", plain).lower()
    for m in re.finditer(r"\b(?:" + "|".join(sorted(_NEGATIONS)) + r")\b((?:\W+[a-z]+){1,3})", text):
        for w in re.findall(r"[a-z]{4,}", m.group(1)):
            if any(w[:5] == c[:5] for c in said):
                return True
    return False


def cut_negation(piece: str, page: str, quote: str) -> bool:
    """The page has a negation right beside the taken text (up to two words before it, one after, in the same sentence)
    and the quote does not show one: 'operate the call centre' cut out of 'shall not operate the call centre'."""
    at = page.find(piece)
    if at < 0 or negations(quote):
        return False
    before = re.split(r"[.;:!?•*]\s|\n\s*\n", page[max(0, at - 40):at])[-1]
    after = re.split(r"(?<!\b[Nn]o)(?<!\bNO)[.;:!?•*]\s|\n\s*\n", page[at + len(piece):at + len(piece) + 30])[0]
    # read with the words that follow, so that 'No 1' and 'Quotation No. 7' stay number labels
    near = _NUMBER_LABEL.sub("#", " ".join(before.split()[-2:]) + " | " + " ".join(after.split()[:3]))
    left, right = near.split("|", 1)
    said = {"not", "no", "non", "nor", "never", "neither", "cannot"}
    return bool(set(negations(left)) & said) or bool(set(negations(" ".join(right.split()[:1]))) & said) or \
        bool(re.search(r"\b(?:without|except|excluding)\s*$", left, re.I))


# real words the list lacks that stand one or two letters from a claim word
_ALSO_REAL = frozenset("hoisted hoist hoisting competed compete competes competing boasted roasted coasted toasted posted hosed deigned resigned assigned "
                       "consigned aligned sported supposed depleted deleted mitigated instigated irritated".split())


@lru_cache(maxsize=1)
def _real_words() -> frozenset[str]:
    """Common words of public tender texts (real_words.txt): a page word found here is not a misreading."""
    return _ALSO_REAL | frozenset(Path(__file__).with_name("real_words.txt").read_text(encoding="utf-8").split())


def _edits(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


STRAY = 30  # letters and digits of scan scraps passed over between two words of a quote


def word_by_word(quote: str, found: str) -> bool:
    """Every word of the quote stands in the page text, one after the other: letter for letter (spaces inside may be lost),
    or misread by a letter or two where the page's word is no real word. Small words (the, of) may be garbled away."""
    text, starts, ends = "", {}, set()
    for m in re.finditer(r"[a-z0-9]+", found.lower()):
        starts[len(text)] = m.group(0)
        text += m.group(0)
        ends.add(len(text))

    def exact(word: str, reach: int) -> int | None:
        """Where the word ends, when it stands within reach: from the start of a page word (or glued to the word before)."""
        i = text.find(word, at, at + reach + len(word))
        while i >= 0:
            if i in starts or i == at:
                return i + len(word)
            i = text.find(word, i + 1, at + reach + len(word))
        return None

    at, inside = 0, False  # inside: the last word ended within a page word, so the next one must follow at once
    for w in re.findall(r"[a-z0-9]+", quote.lower()):
        end = exact(w, 0 if inside else 3 if w in _SMALL else STRAY)
        if end is None and inside and text[at:at + 1] == "s" and at + 1 in ends:  # 'application' of 'applications'
            at, inside = at + 1, False
            end = exact(w, 3 if w in _SMALL else STRAY)
        if end is not None:
            at, inside = end, end not in ends
            continue
        if inside:
            return False
        if w in _SMALL:
            continue
        misread = next((k for k in sorted(starts) if at <= k <= at + STRAY and len(w) >= 4 and starts[k] not in _real_words()
                        and _edits(w, starts[k]) <= (2 if len(w) >= 8 else 1)), None)
        if misread is None:
            return False
        at = misread + len(starts[misread])
    return not inside or (text[at:at + 1] == "s" and at + 1 in ends)


def in_order(quote: str, found: str, least: float = 0.8) -> bool:
    """The page text follows the quote from start to end: parts of two sentences taken in another order make a statement the
    page does not have."""
    q, f = _flat(quote), _flat(found)
    blocks = SequenceMatcher(None, f, q, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size > 1) >= least * len(q)


def kept_exactly(quote: str, found: str) -> bool:
    """Every figure, date, reference number, name, acronym and negation of the quote stands letter for letter in the page
    text found for it, and that text holds no negation (or misread one) that the quote leaves out."""
    if negations(quote) != negations(found):
        return False
    quoted = {m.group(0).lower() for m in _WORD.finditer(quote)}
    if any(_NEGATION_LIKE.fullmatch(m.group(0)) and m.group(0).lower() not in quoted for m in _WORD.finditer(found)):
        return False
    return all(_exact(t, found) for t in _protected(quote))


def _protected(quote: str) -> list[str]:
    """The parts of a quote that must be on the page letter for letter."""
    out = []
    labels = {m.start() for m in _NUMBER_LABEL.finditer(quote)}
    for m in _WORD.finditer(quote):
        w, low = m.group(0), m.group(0).lower()
        if m.start() in labels:
            continue
        currency = re.fullmatch(r"(?:rs|inr)\.?(\d.*)", w, re.I)
        if currency:
            out.append(currency.group(1))
        elif any(c.isdigit() for c in w) or low in _NEGATIONS:
            out.append(w)
        elif low not in _SMALL and w[0].isupper():
            first = not quote[:m.start()].strip(" \"'“”‘’(") or re.search(r"[.!?:]\s*$", quote[:m.start()])
            if (w.isupper() and len(w) >= 2) or not first:
                out.append(w)
    return out


def _span(quote: str, page: str) -> dict[str, Any] | None:
    at = [i for i, c in enumerate(page) if c.isascii() and c.isalnum()]
    text, q = "".join(page[i].lower() for i in at), _flat(quote)
    if len(q) < MIN_LENGTH or not text:
        return None
    seed = SequenceMatcher(None, text, q, autojunk=False).find_longest_match()
    if seed.size < 6:
        return None
    low = max(0, seed.a - seed.b - 15)
    blocks = [b for b in SequenceMatcher(None, text[low:low + len(q) + 40], q, autojunk=False).get_matching_blocks()
              if b.size > 1]
    if not blocks:
        return None
    start, end = low + blocks[0].a, low + blocks[-1].a + blocks[-1].size
    same = sum(b.size for b in blocks)
    a, b = at[start], at[end - 1] + 1
    while a > 0 and page[a - 1].isalnum():
        a -= 1
    while b < len(page) and page[b].isalnum():
        b += 1
    return {"text": page[a:b], "chars": same / len(q), "density": same / max(1, end - start)}


def _exact(token: str, span: str) -> bool:
    if any(c.isdigit() for c in token):  # the whole figure, never a part of a longer one
        return re.search(r"(?<!\d)(?<!\d[.,/\-])" + re.escape(token) + r"(?!\d)(?![.,/\-]\d)", span, re.I) is not None
    if token.lower() in _NEGATIONS:
        return token.lower() in negations(span)
    return re.search(r"\s*".join(map(re.escape, token)), span, re.I) is not None


def _close(word: str, others: list[str], least: float) -> bool:
    return any(abs(len(o) - len(word)) <= 2 and SequenceMatcher(None, o, word, autojunk=False).ratio() >= least
               for o in others)


def match(quote: str, page: str) -> dict[str, Any] | None:
    """{ok: True, text, coverage} for an accepted quote; {ok: False, unreadable: word} when the sentence is on the page but
    a protected word of it is garbled there; None when the quote is not on the page."""
    found = _span(quote, page or "")
    if not found or found["chars"] < MIN_CHARS or found["density"] < MIN_DENSITY:
        return None
    span = found["text"]
    if negations(quote) != negations(span):
        return None
    words = [m.group(0).lower() for m in _WORD.finditer(span)]
    quoted = {m.group(0).lower() for m in _WORD.finditer(quote)}
    if any(_NEGATION_LIKE.fullmatch(w) and w not in quoted for w in words):
        return {"ok": False, "unreadable": "a word that may be a negation"}
    figures = {re.sub(r"\D", "", f) for f in _FIGURE.findall(quote)}
    if any(len(re.sub(r"\D", "", f)) >= 3 and re.sub(r"\D", "", f) not in figures for f in _FIGURE.findall(span)):
        return None  # another figure stands inside the sentence (a table column): it is not this sentence alone
    for token in _protected(quote):
        if _exact(token, span):
            continue
        if any(c.isdigit() for c in token):  # letters among the digits: misread. Clean other digits: another figure
            garbled = any(re.search(r"\d", w) and re.search(r"[a-z]", w) and _close(token.lower(), [w], 0.4) for w in words)
        else:
            garbled = _close(token.lower(), words, 0.6)
        return {"ok": False, "unreadable": token} if garbled else None
    if not word_by_word(quote, span):
        return None
    return {"ok": True, "text": span, "coverage": round(found["chars"], 3)}
