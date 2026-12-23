"""What the client's papers say about the asked work: DECISIONS 2 and 10.

That a project HAS a completion paper proves nothing by itself: the paper may be about a payment switch while the condition
asks for core banking, or say that go-live is still to come. And an order proves the award; whether that is enough follows
from what the condition asks (orders received, a running service, a build, completed work), never from the list of papers a
tender accepts.

The fast model reads, code decides: the words it copies must stand in the paper, dates are taken from those words, and
without a usable answer the project is possible, not proven.
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date
from typing import Any

from . import patterns as P

CLIENT_PAPERS = ("Completion Certificate", "Go-live Certificate", "Client Testimonial", "Installation Certificate")
KINDS = ("orders", "service", "build", "completed")
GOOD = ("asked", "contract")  # the paper proves the asked work
MAX_TEXT = 1800
PER_CALL = 6

KIND_SYSTEM = (
    "You read one condition of a tender about a bidder's past work and answer two questions.\n"
    "1. \"kind\": what work does it ask for?\n"
    "\"service\": running a service over time (hosting, operation, maintenance, support, a call or response centre, facility management).\n"
    "\"build\": implementing, developing, supplying or installing something. When it asks for a build and for running it, choose \"build\".\n"
    "\"completed\": a build, and its words say that it must have been completed, successfully executed or implemented, delivered, or be live.\n"
    "2. \"order_is_enough\": true only when the condition's own words accept work that is not finished: it asks that orders or contracts were "
    "received, awarded or bagged, or it says that ongoing works or works in hand count (also in a second sentence). Otherwise false. That "
    "the condition lists a work order or an agreement among the papers to attach does NOT make it true.\n"
    "Words about the bidder's age, completed financial years, registrations or certificates do not decide anything. Copy the words of the "
    "condition that decide each answer. Reply with JSON {\"kind\": \"service\"|\"build\"|\"completed\", \"words\": \"...\", "
    "\"order_is_enough\": true|false, \"order_words\": \"...\"|null}.")

PAPER_SYSTEM = (
    "A tender condition asks a bidder for certain past work. For each numbered project you get the contract (title, number, date, what it "
    "covers) and the text of the client's own papers about it. Decide what the client's PAPERS say about the ASKED work:\n"
    "\"asked\": a paper itself names the asked work, or a product or module that is that work, as done, delivered, implemented, live or in "
    "use. Other words for the same thing count (CBS or a named core banking product for core banking; website or online system for a "
    "portal).\n"
    "\"contract\": a paper names this contract by its number, date or title, or says the work was done as per the order or agreement, and "
    "says that this contract as a whole is completed, delivered or live, and what the contract covers contains the asked work.\n"
    "\"part\": the papers report only something else: another product, another contract, or a part that is not the asked work.\n"
    "\"pending\": the papers say that go-live or completion of the asked work is still to come, awaited, or under implementation.\n"
    "\"began\": {began}\n"
    "\"nothing\": the papers do not say what was done.\n"
    "Short letters count: one plain sentence that the asked work was done is enough. Copy the sentence that decides exactly from the "
    "paper. Reply with JSON {\"projects\": [{\"n\": 1, \"state\": \"...\", \"words\": \"...\"}]}.")

BEGAN = {  # what shows that the asked work is under way depends on what is asked
    "service": "the papers show that the asked service itself is running or was running (users served, monthly or quarterly charges for "
               "it, operation since a date). A kick-off, a set-up, a test build or an invoice for the build before it is \"part\", not this.",
    "build": "the papers show that the asked work is under way: a kick-off, an accepted milestone, some modules or a stage of this same "
             "work delivered or invoiced, but not that it is done. A letter that only confirms the order, its acceptance or a guarantee, or "
             "announces a first meeting or a start still to come, is \"pending\", not this."}

START_SYSTEM = (
    "You read parts of an order or contract for a service (hosting, operation, maintenance, support). When does the SERVICE itself begin?\n"
    "\"date\": on a fixed calendar date that is written there.\n"
    "\"order\": with the order or the signing, nothing has to be built first.\n"
    "\"after\": only after something is built, installed, tested or goes live.\n"
    "\"not_said\": the text does not tell.\n"
    "Copy the words that decide exactly. If the text plans when go-live happens (for example '9 months from signing'), copy those words "
    "too. Reply with JSON {\"begins\": \"date\"|\"order\"|\"after\"|\"not_said\", \"words\": \"...\", \"go_live\": \"...\"|null}.")

_PAPER_LIST = re.compile(r"work\s+orders?|purchase\s+orders?|certificates?|agreements?|\bLOIs?\b|contract\s+cop(?:y|ies)|documentary|proof", re.I)
_DONE = re.compile(r"\b(?:have|has|having|had)\s+(?:\w+\s+){0,2}?(?:implemented|completed|executed|delivered|commissioned|deployed|installed|"
                   r"carried\s+out)\b|\bsuccessful(?:ly)?\s+(?:implement|complet|execut|deliver|commission|deploy)\w*|\bcompleted\s+(?:projects?|works?)", re.I)
_SERVICE = re.compile(r"\b(?:hosting|O\s*&\s*M|operations?\s+(?:and|&)\s+maintenance|annual\s+maintenance|AMC|support\s+services?|managed\s+services?|"
                      r"facility\s+management|maintaining|maintenance)\b", re.I)
_BUILD = re.compile(r"\b(?:implement|develop|design|suppl|install|deploy|integrat|customi[sz]|migrat)\w*", re.I)
_ORDERS = re.compile(r"\b(?:orders?|contracts?)\s+(?:received|awarded|secured|obtained|in\s+hand)\b|\b(?:received|awarded|secured|bagged|obtained)\b[^.;]{0,60}\b(?:orders?|contracts?|projects?|works?)\b|\bon-?going\b|"
                     r"\bin\s+hand\b|\bunder\s+execution\b", re.I)


# the condition is about the order itself: 'should have received orders', 'orders must have been obtained', 'be holding a contract'
_WON = r"(?:received|obtained|awarded|secured|bagged|won|held|been\s+given)"
_ORDER_ASKED = re.compile(rf"\bhave\s+(?:been\s+)?{_WON}\b[^.;]{{0,80}}\b(?:orders?|contracts?)\b|\b(?:orders?|contracts?)\b[^.;]{{0,120}}\bhave\s+been\s+{_WON}\b|"
                          r"\b(?:be\s+)?(?:holding|holds?)\b[^.;]{0,60}\b(?:orders?|contracts?)\b", re.I)
_FINISHED = re.compile(r"\bcomplet\w*|\bexecuted\b|\bsuccessful\w*|\bdelivered\b|\blive\b|\boperational\b|\bcommissioned\b|\b(?:have|has|had|having)\s+(?:\w+\s+){0,2}?"
                       r"(?:implemented|developed|installed|supplied|built|deployed|set\s*up|carried\s+out)\b|\bgone\s+live\b", re.I)


def _plain(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def on_page(words: str, text: str) -> bool:
    """The copied words stand in the text; a scan may have lost or garbled a word in ten."""
    a, b = _plain(words), _plain(text)
    if len(a) < 6:
        return False
    if a in b:
        return True
    w = a.split()
    return len(w) >= 6 and sum(x in set(b.split()) for x in w) >= 0.9 * len(w)


def condition_kind(text: str) -> str:
    """What the condition asks, by the usual wordings; when in doubt the stricter kind."""
    t = re.sub(r"\bcompleted\s+(?=(?:[\w()]+\s+){0,3}(?:years?|FYs?)\b)", "", text or "", flags=re.I)
    if _ORDERS.search(t):
        return "orders"
    if _DONE.search(t):
        return "completed"
    if _SERVICE.search(t) and not _BUILD.search(t):
        return "service"
    return "build"


def ask_kind(llm: Any, text: str, section: str | None = None) -> str:
    """The kind of condition; the model's 'orders' or 'service' counts only with words that say something about the work, not about the
    papers to attach. Without a usable answer: the usual wordings, but never the lenient 'orders'."""
    rule = condition_kind(text)
    if not getattr(llm, "enabled", False):
        return rule
    got = llm.json_call("condition_kind", KIND_SYSTEM, f"Condition: {text}", max_tokens=240, section=section) or {}
    words = str(got.get("order_words") or "")
    said = len(re.findall(r"[A-Za-z]{3,}", _PAPER_LIST.sub(" ", words))) >= 2 or re.search(r"\b(?:received|awarded|bagged|secured|ongoing|on-going|in\s+hand)\b",
                                                                                         words, re.I)
    if got.get("order_is_enough") is True and on_page(words, text) and said:
        return "orders"
    asked = _ORDER_ASKED.search(text)
    if asked and not _FINISHED.search(text) and not re.search(r"cop(?:y|ies)|attach|submit|proof", text[max(0, asked.start() - 40):asked.end()], re.I):
        return "orders"
    if got.get("kind") in ("service", "build", "completed") and on_page(str(got.get("words") or ""), text):
        if got["kind"] == "completed" and not _FINISHED.search(str(got.get("words") or "")) and not _FINISHED.search(text):
            return "build"  # 'experience of implementing ...' does not say that the work must be finished
        return got["kind"]
    return "build" if rule == "orders" else rule


def paper_text(pages: dict[int, str]) -> str:
    """The first two pages of a client's paper from where it begins to speak, addresses and links left out."""
    t = " ".join(" ".join(str(pages[n]) for n in sorted(pages)[:2]).split())
    t = re.sub(r"https?://\S+|\S+@\S+", "", t)
    m = re.search(r"to\s+whom|certif|subject|sub\s*[:.]|dear|completion", t, re.I)
    return t[max(0, m.start() - 40) if m and m.start() < len(t) * 0.6 else 0:][:MAX_TEXT]


def ask_papers(llm: Any, asked: str, projects: list[dict[str, Any]], section: str | None = None, kind: str = "build") -> dict[Any, dict[str, Any]]:
    """{project key: {state, words, paper}} for projects {key, title, number, date, scope, papers: [(name, text)]}."""
    out: dict[Any, dict[str, Any]] = {}
    for i in range(0, len(projects), PER_CALL):
        group = projects[i:i + PER_CALL]
        body = "\n\n".join(
            f"{n}. CONTRACT: {p.get('title') or '?'} | number {p.get('number') or '?'} | date {p.get('date') or '?'} | covers: "
            f"{str(p.get('scope') or '?')[:700]}\n" + "\n".join(f"   CLIENT'S PAPER ({name}): \"{t}\"" for name, t in p["papers"][:3])
            for n, p in enumerate(group, 1))
        got = llm.json_call("client_papers", PAPER_SYSTEM.replace("{began}", BEGAN["service" if kind == "service" else "build"]), f"ASKED WORK: {asked[:900]}\n\n{body}", max_tokens=250 * len(group) + 100, section=section) \
            if getattr(llm, "enabled", False) else None
        said = {}
        for x in (got or {}).get("projects") or []:
            if isinstance(x, dict) and str(x.get("n")).isdigit():
                said.setdefault(int(x["n"]), x)
        for n, p in enumerate(group, 1):
            x = said.get(n) or {}
            state, words = str(x.get("state") or ""), " ".join(str(x.get("words") or "").split())
            paper = next((name for name, t in p["papers"] if on_page(words, t)), None)
            if state in ("part", "pending", "began", "nothing"):
                out[p["key"]] = {"state": state, "words": words if paper else "", "paper": paper or p["papers"][0][0]}
            elif state == "contract" and paper and only_side_work(words, asked):
                out[p["key"]] = {"state": "part", "words": words, "paper": paper}
            elif state in GOOD and paper and (state == "asked" or names_asked(words, asked)
                                              or names_contract(p, words, next(t for name, t in p["papers"] if name == paper))):
                out[p["key"]] = {"state": state, "words": words, "paper": paper}
            elif n not in said:  # no answer for this project: nothing is known of what its paper says
                out[p["key"]] = {"state": "unasked", "words": "", "paper": p["papers"][0][0]}
            else:
                out[p["key"]] = {"state": "unclear", "words": words if paper else "", "paper": paper or p["papers"][0][0]}
    return out


_SIDE = re.compile(r"\b(?:training|workshops?|awareness|surveys?|feasibility|kick-?\s?off)\b", re.I)
_MAIN = re.compile(r"\b(?:suppl(?:y|ied)|install\w*|implement\w*|commission\w*|deploy\w*|develop\w*|deliver\w*|execut\w*|live|orders?|contracts?|agreements?|projects?|"
                   r"works?|assignments?)\b", re.I)


def only_side_work(words: str, asked: str) -> bool:
    """The sentence reports an activity beside the work (a training, a survey) and nothing of the work or the contract itself."""
    m = _SIDE.search(words)
    return bool(m and not _MAIN.search(words) and _plain(m.group(0)).rstrip("s") not in _plain(asked))


_COMMON = set("""a an the of for in to and or with by at on from its their our any all solution solutions system systems software application applications
service services project projects work works bank banks banking institution institutions government department company implementation implementing
development supply installation maintenance support""".split())


def names_asked(words: str, asked: str) -> bool:
    """The sentence says that something is finished and calls it by the asked name: two neighbouring words of the request, not both common."""
    a, w = _plain(asked).split(), f" {_plain(words)} "
    return bool(_FINISHED.search(words)) and any(x not in _COMMON and len(x) > 2 and f" {x} {y} " in w for x, y in zip(a, a[1:]) if len(y) > 2 and y not in
                                                 ("and", "the", "for", "with", "from"))


def names_contract(p: dict[str, Any], words: str, text: str) -> bool:
    """The paper names THIS contract: its number, its date or its title, or says 'as per the order / agreement / RFP'."""
    t = _plain(text)
    number = _plain(p.get("number") or "")
    if len(number) >= 5 and number.replace(" ", "") in t.replace(" ", ""):
        return True
    when = P.parse_date(str(p.get("date") or "")) or (date.fromisoformat(str(p["date"])[:10]) if re.match(r"\d{4}-\d\d-\d\d", str(p.get("date") or "")) else None)
    if when and any(P._token_date(m) == when for m in P.DATE_TOKEN.finditer(text)):
        return True
    for m in re.finditer(r"\b(?=[\w./-]*\d)[\w.-]+(?:/[\w.-]+)+", str(p.get("scope") or "")):  # a reference number that the order itself carries
        if len(_plain(m.group(0)).replace(" ", "")) >= 6 and not P.DATE_TOKEN.fullmatch(m.group(0)) and _plain(m.group(0)).replace(" ", "") in t.replace(" ", ""):
            return True
    title = {w for w in _plain(p.get("title") or "").split() if len(w) > 3}
    if len(title) >= 2 and len(title & set(t.split())) >= 0.6 * len(title):
        return True
    return bool(re.search(r"\b(?:as\s+per|under|against|in\s+terms\s+of|vide|in\s+accordance\s+with)\b[^.]{0,60}\b(?:order|agreement|contract|RFP|tender|LOI|terms)\b",
                          f"{words} {text}", re.I))


def _after(start: date, months: int) -> date:
    y, m = divmod(start.month - 1 + months, 12)
    return date(start.year + y, m + 1, min(start.day, monthrange(start.year + y, m + 1)[1]))


_PLAN = re.compile(r"go-?\s?live[^.|\n]{0,140}?\b(\d{1,2})\s*(?:\(\s*\w+\s*\)\s*)?months?\b|\bT\s*\+\s*(\d{1,2})\s*months?\b[^.\n]{0,60}go-?\s?live(?![^\n]{0,90}?T\s*\+)|"
                   r"go-?\s?live[^\n]{0,90}?T\s*\+\s*(\d{1,2})\s*months?|\b(\d{1,2})\s*(?:\(\s*\w+\s*\)\s*)?months?\s+from\s+(?:the\s+)?(?:date\s+of\s+)?"
                   r"(?:signing|award|agreement|contract|kick-?\s?off)[^.\n]{0,120}?go-?\s?live", re.I)


def planned_go_live(pages: dict[int, str], order_date: date | None) -> list[tuple[date, int, str]]:
    """[(day, page, words)] of every go-live the contract plans a number of months after its signing, earliest first. A plan shows when
    the service was due, never that it began."""
    out = {}
    for n in sorted(pages) if order_date else []:
        for m in _PLAN.finditer(" ".join(str(pages[n]).split())):
            if re.search(r"\b(?:for|of|period)\s+(?:a\s+period\s+of\s+)?$", m.group(0)[:m.start(next(i for i, g in enumerate(m.groups(), 1) if g)) - m.start()], re.I):
                continue
            if re.search(r"live\W+(?:\w+\W+){0,2}?(?:support|warranty|maintenance|O\s*&\s*M|AMC)\b", m.group(0), re.I):
                continue  # 'after go-live for 3 months', 'go-live support 24 months' is how long something lasts, not when go-live is due
            months = int(next(g for g in m.groups() if g))
            if 1 <= months <= 24:
                out.setdefault(_after(order_date, months), (n, m.group(0)[:120]))
    return [(d, *out[d]) for d in sorted(out)]


def service_start(llm: Any, order_text: str, order_date: date | None, bid: date | None, section: str | None = None,
                  pages: dict[int, str] | None = None) -> dict[str, Any]:
    """{began: bool, why}: does the order itself show that its service was running at the bid date?"""
    got = (llm.json_call("service_start", START_SYSTEM, f"Order or contract, dated {order_date or 'unknown'}:\n{order_text[:7000]}", max_tokens=260,
                         section=section) if getattr(llm, "enabled", False) else None) or {}
    begins, words = got.get("begins"), " ".join(str(got.get("words") or "").split())
    plan = " ".join(str(got.get("go_live") or "").split())
    if begins in ("date", "order", "after") and not on_page(words, order_text):
        begins = None
    if begins == "date":
        days = [d for m in P.DATE_TOKEN.finditer(words) if (d := P._token_date(m))]
        if days and bid and min(days) <= bid:
            return {"began": True, "why": f"its service began on {min(days).isoformat()} by the order ('{words[:140]}')"}
        if days:
            return {"began": False, "why": f"its service begins on {min(days).isoformat()}, after the bid date"}
    if begins == "order" and order_date and bid and order_date <= bid:
        return {"began": True, "why": f"its service begins with the order of {order_date.isoformat()} ('{words[:140]}')"}
    if begins == "after":
        src = plan if plan and on_page(plan, order_text) else words
        m = re.search(r"(\d{1,2})\s*(?:\(\s*\w+\s*\)\s*)?months?|\(?\b(" + "|".join(P.NUM_WORDS) + r")\b\)?\s*months?", src, re.I)
        n = (int(m.group(1)) if m and m.group(1) else P.NUM_WORDS.get(m.group(2).lower())) if m else None
        if n and order_date:
            planned = _after(order_date, n)
            late = f", {'after' if bid and planned > bid else 'before'} the bid date" if bid else ""
            return {"began": False, "why": f"its service follows go-live, planned for {planned.isoformat()} ('{src[:120]}'){late}; no paper shows that it began"}
        plans = planned_go_live(pages or {}, order_date)
        if plans:
            days = " and ".join(dict.fromkeys(d.isoformat() for d, _, _ in (plans[0], plans[-1])))
            late = "" if not bid else ", all after the bid date" if plans[0][0] > bid else ", all before the bid date" if plans[-1][0] <= bid else \
                f", {'the later one' if len(plans) > 1 else 'that'} after the bid date"
            return {"began": False, "why": f"its service follows go-live, which the contract plans for {days} ('{plans[-1][2]}'){late}; "
                    "no paper shows that it began"}
        return {"began": False, "why": f"its service follows a build or go-live ('{words[:120]}'); no paper shows that it began"}
    return {"began": False, "why": "no paper shows that the service began"}


def proven(kind: str, state: str | None, began: bool = False) -> bool:
    """DECISIONS 10: is the asked work shown, given what the condition asks and what the papers say?"""
    if kind == "orders" or state in GOOD:
        return True
    return kind in ("service", "build") and state == "began" or kind == "service" and began


def order_windows(pages: dict[int, str], limit: int = 7000) -> str:
    """The parts of an order that can tell when its service begins."""
    out, size = [], 0
    for n in sorted(pages):
        t = " ".join(str(pages[n]).split())
        last = -1
        for m in re.finditer(r"go-?\s?live|commenc\w+|effective\s+(?:date|from)|with\s+effect|stabili[sz]ation|\bmonths?\s+from\b|period\s+of|"
                             r"operations?\s+(?:and|&)\s+maintenance|\bO\s*&\s*M\b|hosting|annual\s+maintenance|\bAMC\b", t, re.I):
            if m.start() < last:
                continue
            a, last = max(0, m.start() - 160), min(len(t), m.end() + 240)
            piece = f"[p.{n}] {t[a:last]}"
            if size + len(piece) > limit:
                return "\n".join(out)
            out.append(piece)
            size += len(piece)
    return "\n".join(out)


REFUSED = {"part": "its client's paper ({paper}) names other work", "pending": "its client's paper ({paper}) says that the work is still to come",
           "began": "its client's paper ({paper}) shows that the work began, not that it is done",
           "nothing": "its client's paper ({paper}) does not say what was done", "unclear": "its client's paper ({paper}) does not name the asked work",
           "unasked": "whether its client's paper ({paper}) shows the asked work could not be checked (no answer of the model)"}


def reason(got: dict[str, Any]) -> str:
    said = f" ('{got['words'][:160]}')" if got.get("words") else ""
    return REFUSED.get(got.get("state") or "", REFUSED["unclear"]).format(paper=got.get("paper")) + said + ": possible, not proven"
