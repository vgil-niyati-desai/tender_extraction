"""Contract terms, price lines and price rules: one extra pass after the finished rubric, through the shared reader (``list_reader``).

The model finds a clause, copies its words and says which topic it is; ``list_reader`` keeps only words that stand on the page. Every figure must
stand in the copied words, or it is dropped and the row says ``unread``. What a figure means for VGIL is decided by plain rules
(``commercial.flags``, ``financial.checks``), never here. Fields that exist already (tender_meta, evaluation_method, contract_terms) stay as they are.

Every page is asked. Whatever is missing all the same (a page without an answer, a row left out, a stand-in model, a file nobody could read) is counted,
said in ``block_status`` and in the job's issues, and the job is not 'complete'.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from typing import Any, Callable

from ..settings import Settings
from .gateway import Gateway
from . import price_form, term_pages, term_words as words
from .list_reader import FAILED, FOUND, NONE, SEPARATE_FILE, Reading, read_rows

logger = logging.getLogger(__name__)
PURPOSE = "commercial_financial"
BLOCKS = ("commercial_terms", "price_schedule", "price_rules")

TERMS = {  # topic: what the model is told
    "emd": "amount and form of the earnest money deposit / bid security",
    "emd_exemption": "who is or is not exempted from EMD or tender fee; who = every group named: MSE (micro and small), MSME, NSIC, startup, orders (only as government orders allow), none (no exemption)",
    "tender_fee": "tender fee, document cost, processing fee; who = included or extra when the words say how GST is added",
    "performance_security": "size of the performance guarantee / security deposit: number in % or INR, base",
    "security_timing": "how soon after the award the performance guarantee is to be given: number and unit",
    "security_validity": "how long the performance guarantee must stay valid, also as time beyond the contract: number and unit",
    "retention": "money held back until later: number in %",
    "payment_milestone": "one row per milestone or cost head, also when it only says monthly or quarterly: number in %, base",
    "payment_period": "days or months until an invoice is paid",
    "advance_payment": "advance or mobilisation advance; who = allowed or not_allowed",
    "pay_when_paid": "the bidder is paid only after the buyer's own client has paid",
    "delay_damages": "liquidated damages or penalty for delay: number, unit, per, base; cap and cap_base",
    "sla_uptime": "uptime or availability asked, in %; not downtime, recovery time or response time",
    "sla_penalty": "deduction for missed service levels: number, unit, per, base; cap and cap_base",
    "warranty": "length of the warranty",
    "support_period": "length of AMC, ATS or operation and maintenance",
    "contract_period": "length of the contract; one row per part when it is printed in parts (build, support); not the deadline of one delivery",
    "extension": "possible extension of the contract",
    "liability": "limit of the bidder's liability: number in % of base; who = capped, unlimited, or capped_with_exceptions (some losses stay without a cap)",
    "indemnity": "what the bidder indemnifies",
    "termination_convenience": "the buyer may end the contract without a fault of the bidder: number and unit of the notice",
    "termination_default": "ending the contract for the bidder's fault: number and unit of the time to put the fault right, or of the notice; not force majeure",
    "ip_ownership": "who owns the software made or supplied, not the buyer's own data and papers; who = client_all (everything), client_custom (only work made for this project), bidder, or licence",
    "source_code": "source code to be handed over; who = handover or escrow",
    "data_location": "where data or data centres must be",
    "insurance": "insurance the bidder must hold",
    "integrity_pact": "integrity pact to be signed",
    "local_content": "Make in India, local content, purchase preference",
    "jurisdiction": "courts or law that apply",
    "arbitration": "arbitration; who = client (the buyer alone names the arbitrator) or mutual",
}
RULES = {
    "tax_basis": "are quoted prices with or without GST / taxes; who = included or excluded",
    "bid_validity": "how long the bid or the quoted price must stay valid; not a bank guarantee",
    "firm_price": "prices firm, escalation, price variation",
    "award_rule": "how the winner is chosen; who = L1 or QCBS; for QCBS number = technical weight in %, never the marks needed to qualify",
    "price_formula": "the formula for the financial score, copied with its symbols",
    "price_basis": "how prices are asked: lump sum, per branch, user, transaction or month, man-months, percentage",
    "evaluated_part": "which quoted prices are added up for the evaluation; who = all or part (part: some quoted prices do not count)",
    "price_limit": "ceiling, estimated value, cap on one line, limit below or above which a price is rejected",
    "blank_price": "what an empty or zero price means",
    "arithmetic": "which figure wins when totals, rates or words differ",
    "price_envelope": "where prices may or may not be shown (technical bid, separate cover)",
    "separate_price_file": "the price form or bill of material is in another file, attached separately, or only on the portal",
    "reverse_auction": "reverse auction",
    "stated_count": "a number of branches, users, sites, servers or licences the scope names; number, and unit = the thing counted",
}
UNITS = ("%", "INR", "hours", "days", "weeks", "months", "years")
PERS = ("hour", "day", "week", "fortnight", "month", "quarter", "year", "incident")
BASES = ("contract_value", "implementation_cost", "delayed_part", "monthly_payment", "quarterly_payment", "yearly_payment", "estimated_value", "bid_price", "other")
_WHO = {"emd_exemption": ("MSE", "MSME", "NSIC", "startup", "orders", "none"), "advance_payment": ("allowed", "not_allowed"), "liability": ("capped", "unlimited", "capped_with_exceptions"),
        "ip_ownership": ("client_all", "client_custom", "bidder", "licence"), "source_code": ("handover", "escrow"), "arbitration": ("client", "mutual"), "tax_basis": ("included", "excluded"),
        "award_rule": ("L1", "QCBS"), "tender_fee": ("included", "extra"), "evaluated_part": ("all", "part")}
DISTINCT = ("topic", "number", "unit", "item_no")  # 'paid in 30 days and ended with 7 days notice', '26 branches and 3 ATMs': two rules on the same words
GOVERNS = ("amendment", "extension")  # files that change the tender (harvest.file_roles); every other file can only contradict it
FIELDS = ("topic", "number", "unit", "per", "base", "cap", "cap_base", "who", "item_no", "quantity", "quantity_unit", "section", "total_of")

SYSTEM = (
    "You read pages of an Indian public tender and list its contract terms and price rules for the bid team. Return STRICT JSON only: "
    '{"rows": [{"topic": "...", "text": "...", "page": 12, ...}]}. '
    "`text` is copied word for word from the page: the sentence, or the table row, that states the rule with its figures; to the end of the sentence, with its maximum and its exceptions, at most 1200 characters; never reworded, never joined from two places. "
    "One row per rule. When the tender states a rule twice, or in two ways, give both rows. Leave out headings, tables of contents, definitions, and functions the software itself must have "
    "(a penalty the software must calculate is not a contract penalty). Only the authority's own words count: in minutes, clarifications and replies to queries take the reply, never a bidder's question, request or suggestion, and nothing when the reply is 'no change'. Return {\"rows\": []} when the pages state none.\n"
    "Contract terms:\n" + "\n".join(f"- {k}: {v}" for k, v in TERMS.items()) + "\n"
    "Price rules:\n" + "\n".join(f"- {k}: {v}" for k, v in RULES.items()) + "\n"
    "Price form:\n- price_line: one row per line the bidder must quote. text = the item's description as printed; item_no, quantity and quantity_unit as printed; section = heading of its table; "
    "for a total line, total_of = the line numbers its formula adds, as printed.\n"
    "Other fields. Fill in number and unit whenever the copied words show the figure, also in a form such as 'Bid Validity (Days) 180'; leave out what they do not show: number (digits only), unit (" + ", ".join(UNITS) + "), per (" + ", ".join(PERS) + "), base (" + ", ".join(BASES) + "), "
    "cap (upper limit in %), cap_base (as base), who (as listed above; an array when several). "
    "contract_value = the whole contract, order or project. Never fill in a figure the words do not show."
)

def _choice(value: Any, allowed: tuple[str, ...]) -> str | None:
    v = str(value or "").strip().lower()
    return next((a for a in allowed if a.lower() == v), None)


def _who(topic: str, value: Any) -> list[str]:
    allowed = _WHO.get(topic, ())
    return list(dict.fromkeys(c for v in (value if isinstance(value, list) else [value]) if (c := _choice(v, allowed))))


def _number(value: Any) -> float | None:
    m = re.fullmatch(r"\s*(?:Rs\.?|INR|₹)?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:%|/-)?\s*", str(value if value is not None else ""), re.I)
    return float(m.group(1).replace(",", "")) if m else None


_TIMES = ("days", "weeks", "months", "years")
_KIND = {"emd": ("INR",), "tender_fee": ("INR",), "performance_security": ("%",), "retention": ("%",), "sla_uptime": ("%",), "payment_period": _TIMES, "security_timing": _TIMES, "security_validity": _TIMES, "warranty": _TIMES, "support_period": _TIMES,
         "contract_period": _TIMES, "termination_convenience": _TIMES, "bid_validity": _TIMES}  # subjects with one kind of figure
_MINIMUM = re.compile(r"\bminimum\b|\bat\s+least\b|\bqualif\w*\s+(?:marks|score)|\bout\s+of\s+100\b", re.I)


def term(row: dict, page: str = "") -> dict:
    """A term or rule with its checked values. ``unread``: the model gave a value the copied words do not carry; it is dropped. ``cut``: the page's
    sentence goes on after the copied words. ``by_code``: the model gave no figure and a rule took the only one of the sentence; it may measure
    something else, so a person confirms it."""
    text, topic = row["text"], row["topic"]
    out = {"topic": topic, "text": text, "file": row["file"], "page": row["page"]}
    given = {k: row.get(k) for k in ("number", "cap") if row.get(k) not in (None, "")}
    number, cap, unit, per = _number(given.get("number")), _number(given.get("cap")), _choice(row.get("unit"), UNITS), _choice(row.get("per"), PERS)
    bad = by_code = False
    if topic == "stated_count":
        unit = re.sub(r"\s+", " ", str(row.get("unit") or "")).strip().lower() or None
        if number is not None and not (unit and words.count_ok(number, unit, text)):
            number = unit = None
    elif number is not None:
        has_cap = topic in ("delay_damages", "sla_penalty")  # the rate is not the figure the words call a maximum
        number = words.amount(number, unit, text, page, cap=False if has_cap else None)
        unit = unit if number is not None else None
    elif topic in _KIND and (one := words.only(_KIND[topic], text)):  # the model copied the words and left the figure out: the words show just one
        number, unit = one
        by_code = not words.form_line(text, topic)
    if topic == "award_rule" and number is not None and "QCBS" not in _who(topic, row.get("who")) and _MINIMUM.search(text):
        number = unit = None  # marks needed to qualify are no weight
        given.pop("number", None)
    if cap is not None:
        cap = words.amount(cap, "%", text, cap=True)
    if per and not words.per_ok(per, number, text):
        per, bad = None, bad or topic == "delay_damages"  # only there a flag rests on it
    who = _who(topic, row.get("who"))
    if not who and topic in ("tax_basis", "tender_fee") and (side := words.tax_side(text)):
        who = [side if topic == "tax_basis" else {"excluded": "extra"}.get(side, side)]
    if who or topic in ("emd_exemption", "tax_basis"):
        who, differs = words.choices(topic, who, text)
        bad = bad or differs
    bases = {k: b for k in ("base", "cap_base") if (b := _choice(row.get(k), BASES)) and words.base_ok(b, text)}
    out.update(number=number, cap=cap, unit=unit, per=per, who=who, **bases)
    short = words.cut_short(text, page)
    out["unread"] = bad or short or by_code or any(out[k] is None for k in given)
    if by_code:
        out["by_code"] = True
    if short:
        out["cut"] = True
    return {k: v for k, v in out.items() if v not in (None, [])}


_FOOTER = re.compile(r"^\W*(?:\d+\s*\|\s*)?p\s*a\s*g\s*e\b.*$|^\W*\d+\s+of\s+\d+\W*$", re.I)


def _next_no(no: str) -> str | None:
    """'1' -> '2', '1.09' -> '1.10', 'b' -> 'c'."""
    if m := re.fullmatch(r"(.*?)(\d+)", no):
        return m.group(1) + str(int(m.group(2)) + 1).zfill(len(m.group(2)))
    return chr(ord(no) + 1) if re.fullmatch(r"[a-yA-Y]", no) else None


def _around(text: str, page: str, no: str) -> list[str]:
    """The table row an item stands in, once per place it is printed. Its number may stand alone on a line before it; its cells may follow line by line,
    up to the next item. Without a number the row's end is not known: only its own line and the cells right after it count."""
    lines = [re.sub(r"\s+", " ", x).strip() for x in page.split("\n") if x.strip() and not _FOOTER.match(x)]
    flat, starts = "", []
    for x in lines:
        starts.append(len(flat))
        flat += x + " "
    own = lambda x: re.fullmatch(rf"\(?{re.escape(no)}[.)]*", x, re.I) if no else None  # noqa: E731
    out = []
    for m in re.finditer(r"\s+".join(map(re.escape, text.split())), flat, re.I):
        first, last = max(n for n, s in enumerate(starts) if s <= m.start()), max(n for n, s in enumerate(starts) if s < m.end())
        head = next((n for n in range(first - 1, max(-1, first - 4), -1) if own(lines[n])), None)
        before = (lines[first] + " ")[:max(0, m.start() - starts[first])]
        printed = no if no else (g.group(1) if (g := re.fullmatch(r"\(?(\d{1,3}(?:\.\d+)*|[a-z])[.)]*\s*", before, re.I)) else "")  # the model gave none: the one at the head of the line
        numbered = head is not None or bool(printed and re.match(rf"\(?{re.escape(printed)}[.)]*\s", lines[first], re.I))
        after, coming = [], _next_no(printed) if numbered else None
        for x in lines[last + 1:last + 7]:
            if coming and re.match(rf"\(?{re.escape(coming)}[.)]*\s+\S", x, re.I):  # the next number with words behind it
                break
            if coming and after and re.fullmatch(rf"\(?{re.escape(coming)}[.)]*", x, re.I):  # alone on its line it may be the quantity, right after the item
                break
            if not numbered and re.match(r"\(?(?:\d{1,3}(?:\.\d+)*|[a-z])[.)]*\s+(?=.*[A-Za-z]{2}.*\d)", x, re.I):  # a number, words and a figure of its own: another item's row
                break
            after.append(x)
            if not numbered and re.search(r"[A-Za-z]{2}", x):
                break
        out.append(" ".join([*lines[first if head is None else head:last + 1], *after]))
    return out


def price_line(row: dict, page_text: str) -> dict:
    """Number, quantity and unit must stand in the item's own table row; the heading of its table and a total's formula anywhere on the page."""
    out = {"text": row["text"], "file": row["file"], "page": row["page"]}
    whole = [re.sub(r"\s+", " ", page_text)]
    near = _around(row["text"], page_text, re.sub(r"\s+", "", str(row.get("item_no") if row.get("item_no") is not None else "")).strip(".()"))
    for k in ("item_no", "quantity", "quantity_unit", "section", "total_of"):
        v = re.sub(r"\s+", " ", str(row.get(k) if row.get(k) is not None else "")).strip()
        if v and any(re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", x, re.I) for x in (whole if k in ("section", "total_of") else near)):
            out[k] = v
        elif v:
            out["unread"] = True
    return out


def _repeats(rows: list[dict], raw: list[tuple]) -> list[dict]:
    """A page two calls share can be read twice, once with fewer values, or a clause once whole and once in part: a row that says nothing more than its
    twin goes. ``raw``: the figures the
    model gave. A row that lost a figure in the checks goes only when its twin was given the very same one: else it is another rule, for a person."""
    said = [{k: v for k, v in r.items() if k not in ("unread", "cut", "by_code", "text")} for r in rows]
    words_of = [_letters(r["text"]) for r in rows]

    def within(n: int, m: int) -> bool:
        if words_of[n] not in words_of[m] or words_of[n] == words_of[m] and m > n and said[n] == said[m]:
            return False
        if not all(k in said[m] and said[m][k] == v for k, v in said[n].items()):
            return False
        return (said[n] != said[m] or words_of[n] != words_of[m] or m < n) and (not rows[n].get("unread") or rows[n].get("by_code") or raw[n] == raw[m])

    return [r for n, r in enumerate(rows) if not any(m != n and within(n, m) for m in range(len(rows)))]


_ALSO = {"emd": r"\bearnest\b|\bbid\s+security\b", "emd_exemption": r"\bearnest\b|\bexempt", "ip_ownership": r"\bIPRs?\b|\bintellectual\b", "delay_damages": r"\bliquidated\b|\bLDs?\b|\bpenalt",
         "termination_convenience": r"\bterminat", "termination_default": r"\bterminat"}  # other words for a subject than its own name


def _topic(value: Any, text: str = "") -> str:
    """The subject the model names. It sometimes stops early ('em' for 'emd'): the shortest name that starts so, when every other one goes on from it and
    the copied words speak of it. It writes 'em' over clauses that fit no subject too (a turnover, a number of staff): those stay unknown."""
    v = re.sub(r"[\s\-]+", "_", str(value or "").strip().lower())
    known = sorted((k for k in (*TERMS, *RULES, "price_line") if len(v) > 1 and k.startswith(v)), key=len)
    if v in known or not known or not all(k.startswith(known[0]) for k in known):
        return v
    named = r"\b(?:" + "|".join(re.escape(w) for w in known[0].split("_") if len(w) > 2) + ")"
    return known[0] if re.search(named, text, re.I) or known[0] in _ALSO and re.search(_ALSO[known[0]], text, re.I) else v


def sort_rows(rows: list[dict], page_text: dict[tuple[str, int], str]) -> tuple[dict[str, list[dict]], int]:
    """(the three blocks, rows that name no known subject)."""
    blocks: dict[str, list[dict]] = {"commercial_terms": [], "price_schedule": [], "price_rules": []}
    raw: dict[str, list[tuple]] = {"commercial_terms": [], "price_rules": []}
    unknown = 0
    for row in rows:
        topic, page = _topic(row.get("topic"), str(row.get("text") or "")), page_text.get((row["file"], row["page"]), "")
        row = {**row, "topic": topic}
        if topic in TERMS or topic in RULES:
            name = "commercial_terms" if topic in TERMS else "price_rules"
            blocks[name].append(term(row, page))
            raw[name].append((_number(row.get("number")), _number(row.get("cap"))))
        elif topic == "price_line":
            blocks["price_schedule"].append(price_line(row, page))
        else:
            unknown += 1
    for name in ("commercial_terms", "price_rules"):
        blocks[name] = _repeats(blocks[name], raw[name])
    for name, prefix in (("commercial_terms", "CT"), ("price_schedule", "PL"), ("price_rules", "PR")):
        blocks[name] = [{"id": f"{prefix}-{n}", **r} for n, r in enumerate(blocks[name], 1)]
    return blocks, unknown


def _same_model(asked: Any, answered: Any) -> bool:
    a, b = (re.sub(r"[^a-z0-9]", "", str(x or "").lower()) for x in (asked, answered))
    return bool(a) and a in b


def _letters(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _places(pages: list[dict]) -> str:
    named = [f"{p['file']} p.{p['page']}" for p in pages]
    return ", ".join(named[:12]) + (f" and {len(named) - 12} more" if len(named) > 12 else "")


def _lean(page: dict) -> dict:
    """The page without its empty lines: a model that copies '2.6. EMD' and dozens of blank lines after it does not stop until its answer is cut off."""
    return {**page, "text": re.sub(r"[^\S\n]*\n(?:[^\S\n]*\n)+", "\n", str(page.get("text") or ""))}


def _respaced(text: str, page: str) -> str:
    """The page's own words when the copy differs from them only in its spaces ('<95%&>=90%(5%of' for '<95% & >=90% (5% of'); else the copy as it is."""
    want = re.sub(r"\s+", "", text).lower()
    if len(want) < 8 or re.search(r"\s+".join(map(re.escape, text.split())), page, re.I):
        return text
    at = [n for n, c in enumerate(page) if not c.isspace()]
    flat, start = "".join(page[n].lower()[:1] for n in at), 0
    while (i := flat.find(want, start)) >= 0:
        a, b = at[i], at[i + len(want) - 1] + 1
        if not (a and page[a - 1].isalnum() and page[a].isalnum()) and not (b < len(page) and page[b].isalnum() and page[b - 1].isalnum()):
            return " ".join(page[a:b].split())
        start = i + 1
    return text


class _Respacing:
    """The gateway; in its answers the copied words get the page's own spaces, so that ``list_reader`` finds them there."""

    def __init__(self, inner: Any):
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def chat(self, **kw: Any) -> Any:
        got = self._inner.chat(**kw)
        try:
            answer = json.loads(got.content)
            for row in answer["rows"]:
                row["text"] = _respaced(row["text"], kw["messages"][-1]["content"])
        except (KeyError, TypeError, ValueError, AttributeError):
            return got  # not the asked form: the reader deals with it
        return replace(got, content=json.dumps(answer, ensure_ascii=False))


def _left_out(pages: list[dict], reissued: list[tuple[str, list[dict]]]) -> list[str]:
    """A reprint of the whole RFP may leave a clause out, and nothing else would say so: the RFP pages with a sentence the reprint does not repeat."""
    said, size = [], sum(len(_letters(p.get("text"))) for p in pages)
    for name, pgs in reissued:
        text = "".join(_letters(p.get("text")) for p in pgs)
        if len(text) < 0.6 * size:
            continue  # an extract, no reprint
        gone = [p for p in pages if any(len(x) > 30 and x not in text for x in map(_letters, re.split(r"(?<=[.;:])\s+|\n\s*\n", str(p.get("text") or ""))))]
        if gone:
            said.append(f"{name} prints the RFP again and leaves out or changes text of {len(gone)} pages: {_places(gone)}. What it leaves out is not judged here")
    return said


def account(every: list[dict], got: Reading, unknown: int, calls: list[dict], unread_files: list[str]) -> tuple[dict[str, int], list[str]]:
    """What was there against what was asked and answered, and every difference in words. An empty list is the only way to 'complete'."""
    with_text = [p for p in every if str(p.get("text") or "").strip()]
    asked = {(p["file"], p["page"]) for p in with_text}
    unanswered = {(p["file"], p["page"]) for p in got.not_read}
    counts = {"pages": len(every), "pages_asked": len(asked), "pages_answered": len(asked - unanswered), "pages_blank": len(every) - len(with_text) - len(unanswered - asked),
              "rows_read": len(got.rows) + got.dropped, "rows_kept": len(got.rows) - unknown}
    warnings = []
    poor = {(p["file"], p["page"]) for p in every if p.get("method") == "read_failed"}  # their text, if any, was asked; nobody vouches for it
    scans, silent = ([p for p in got.not_read if ((p["file"], p["page"]) in poor) is bad] for bad in (True, False))
    if scans:
        warnings.append(f"{len(scans)} of {len(every)} pages could not be read from the scan: {_places(scans)}")
    if silent:
        warnings.append(f"no answer for {len(silent)} of {len(every)} pages: {_places(silent)}")
    if got.dropped:
        warnings.append(f"{got.dropped} rows were left out: they came without words that stand on the page")
    if unknown:
        warnings.append(f"{unknown} rows were left out: they name no known subject")
    nameless = sum(not c.get("response_model") for c in calls if not c.get("error_code"))
    if nameless:
        warnings.append(f"{nameless} answers do not say which model gave them")
    others = sorted({str(c["response_model"]) for c in calls if c.get("response_model") and not _same_model(c.get("model"), c["response_model"])})
    if others:
        warnings.append(f"another model answered in place of {calls[0].get('model')}: {', '.join(others)}")
    if unread_files:
        warnings.append(f"files not read: {', '.join(unread_files)}")
    return counts, warnings


def gaps_of(rubric: dict) -> list[str]:
    """The same for a rubric that was read before: what its blocks say is missing."""
    status = rubric.get("block_status") if isinstance(rubric.get("block_status"), dict) else {}
    said = [w for b in BLOCKS if isinstance(status.get(b), dict) and not status[b].get("complete", True) for w in status[b].get("warnings") or ["not complete"]]
    return [f"Contract and price terms: {w}" for w in dict.fromkeys(said)]


def add(rubric: dict, pages: list[dict], amendments: list[tuple[str, list[dict]]], gateway: Callable[[], Gateway], cfg: Settings, unread_files: list[str] | None = None,
        reissued: list[tuple[str, list[dict]]] | None = None) -> list[str]:
    """Adds the three blocks and their ``block_status``; gives back what is missing, in words. Every page with text is asked: none is chosen,
    cut or capped here. ``reissued``: files the pipeline set aside because they repeat the RFP; their pages that are not word for word the RFP's are
    read too, and what they say otherwise is a contradiction for a person. A failure leaves everything else as it is."""
    try:
        known = {_letters(p.get("text")) for p in pages}
        again = [p for _, pgs in reissued or [] for p in pgs if _letters(p.get("text")) not in known or p.get("method") == "read_failed"]
        every, gw = pages + [p for _, pgs in amendments for p in pgs] + again, gateway()
        before = len(getattr(gw, "calls", []))
        got = read_rows([_lean(p) for p in every], _Respacing(gw), cfg, purpose=PURPOSE, system=SYSTEM, fields=FIELDS, distinct=lambda row: tuple(row.get(f) for f in DISTINCT))
        calls = [c for c in list(getattr(gw, "calls", []))[before:] if c.get("purpose") == PURPOSE]
        rfp, names = " ".join(_letters(p.get("text")) for p in pages), {n for n, _ in reissued or []}
        got.rows = [r for r in got.rows if r["file"] not in names or _letters(r["text"]) not in rfp]  # the unchanged clauses of a reprint are the RFP's
        blocks, unknown = sort_rows(got.rows, {(p["file"], p["page"]): str(p.get("text") or "") for p in every})
        roles = {p["file"]: str(p.get("doc_role") or "") for _, pgs in amendments for p in pgs} | dict.fromkeys(names, "reprint")
        order = {name: n for n, (name, _) in enumerate(amendments, 1) if roles.get(name) in GOVERNS}
        for r in (r for rows in blocks.values() for r in rows if r["file"] in roles):
            r["file_role"] = roles[r["file"]] or "other"
            if r["file"] in order:
                r["amendment"] = order[r["file"]]  # 1 = the first; a later one governs. A notice, a reply or a form never does
        counts, warnings = account(every, got, unknown, calls, unread_files or [])
        warnings += _left_out(pages, reissued or [])
        failed = counts["pages_asked"] == 0 or counts["pages_answered"] == 0
        if failed and not warnings:
            warnings.append("no page with text was there to read")
        blocks["price_schedule"], aside = price_form.split(blocks["price_schedule"], every)
        look = term_pages.missed(every, blocks, got.not_read)
        state = {n: FAILED if failed else FOUND if rows else NONE for n, rows in blocks.items()}
        if state["price_schedule"] == NONE and any(r["topic"] == "separate_price_file" for r in blocks["price_rules"]):
            state["price_schedule"] = SEPARATE_FILE
    except Exception as error:  # noqa: BLE001 - the extra pass never costs the tender its rubric
        logger.error("Commercial and financial terms could not be read: %s", type(error).__name__)
        blocks, state, counts, warnings, got = dict.fromkeys(BLOCKS, []), dict.fromkeys(BLOCKS, FAILED), {}, ["the step failed"], Reading()
        look, aside = {}, []
    for name in BLOCKS:
        rubric[name] = blocks[name]
        rubric.setdefault("block_status", {})[name] = {"state": state[name], "complete": not warnings, "warnings": warnings, "not_read": got.not_read, "dropped": got.dropped, "counts": counts, "look": look.get(name, [])}
    form = rubric["block_status"]["price_schedule"]
    form["set_aside"] = aside  # printed, but in a table of another kind: shown apart, never as a line to quote
    if aside and form["state"] == NONE:  # nothing is left: the price form may still be among them, or on a page that gave no line
        form.update(complete=False, warnings=[*form["warnings"], f"no price form was found; all {len(aside)} lines that were read stand in tables of another kind: {_places(aside)}"])
    return gaps_of(rubric)
