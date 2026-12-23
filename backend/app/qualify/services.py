"""Rows about a service the bidder delivers, shown by the words of its own client papers (rules only, no model).

* ``service_parts``: a row that names two or more services in one phrase ('onsite and ongoing support'). One search and
  one part per service; a paper counts for a service only where its page shows THAT service's own words.
* ``graded_hosting_parts``: the bidder must host from a data centre of a stated tier. A client's hosting paper that
  states the tier shows such hosting was contracted; the site's certificate stays the paper to get.

Both give at most Partially Meets: a client paper that names a service does not check every word of the condition.
Papers dated after the bid date are not used.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from .context import PROOF_RANK, Ctx, EvidenceBag, part
from .pms_client import PMSError
from .policy import PARTIAL, UTV

CLIENT_PAPERS = {t for t in PROOF_RANK if t != "CA Certificate"}
CONFIRMATIONS = ("Completion Certificate", "Client Testimonial")  # a client's own words, searched on their own
MAX_PAPERS = 3
# a staff profile bound into a contract ('Role played: ... Activities performed: ...') tells of a person, not of the work
_PROFILE = re.compile(r"\brole\s+p\w*ayed\b|\bactivities\s+performed\b|\bcurriculum\s+vitae\b|\bpositions?\s+held\b", re.I)
_NEGATED = re.compile(r"\b(?:not|no|excluding|excludes?|excluded|without|except)\b[^.;]{0,60}$", re.I)
_SUPPORT = r"(?:sup+[o0]rt|engineers?|staff|personnel|resources?|maintenance)"

# (word of the row, words a page must show, searches)
SERVICES = (
    ("onsite", re.compile(r"\bon-?\s?s[il1]te\b|\bresident\b", re.I),
     re.compile(rf"\bon-?\s?s[il1]te\b\W+(?:(?!training)[\w-]+\W+){{0,3}}{_SUPPORT}\b|\b{_SUPPORT}\b[^.;\n]{{0,25}}\bon-?\s?s[il1]te\b|"
                rf"\bresident\s+(?:engineers?|staff|support)\b", re.I),
     ["onsite support", "onsite engineer", "resident engineer"]),
    ("ongoing", re.compile(r"\bon-?go[il1]ng\b|\bcontinu(?:ous|ed|ing)\b|\bpost[\s-]*implementation\b", re.I),
     re.compile(r"\bon-?go[il1]ng\s+(?:[a-z]+\s+){0,3}(?:support|maintenance)\b|\bcontinu\w+\s+(?:to\s+)?(?:support|maintenance)\b|"
                r"\bannual\s+(?:maintenance|technical\s+support)\b|\bAMC\b|"
                r"\bsupport\s+services?\s+(?:being\s+|are\s+)?(?:provided|received|rendered)\b|\bcontinues?\s+to\s+support\b|"
                r"\boperations?\s+(?:and|&)\s+maintenance\s+support\b|\btechnical\s+support\s+whenever\b", re.I),
     ["ongoing support", "support services provided", "annual maintenance support"]),
)


# what may stand between two services named together: 'and', 'as well as', list marks, the shared noun
_JOIN = r"(?:[\s,&/().;:]|\band\b|\bas\s+well\s+as\b|\balong\s+with\b|\bplus\b|\bor\b|\b(?:a|b|i|ii)\b(?=\))|\b" + _SUPPORT + r"\b|\bservices?\b)*"


def named_services(phrase: str) -> list[tuple[str, re.Pattern, list[str]]]:
    """[(name, words a page must show, searches)] when the text names two or more services together, each with words of
    its own ('Onsite & Ongoing Support', '(a) on site support and (b) continuous support'); [] otherwise, and the row's
    subject is searched as one phrase."""
    text = phrase or ""
    for first in SERVICES:
        for m in first[1].finditer(text):
            for other in SERVICES:
                n = other[1].search(text, m.end()) if other is not first else None
                if n and re.fullmatch(_JOIN, text[m.end():n.start()], re.I) and \
                        re.match(rf"\W*(?:[\w-]+\W+){{0,2}}{_SUPPORT}\b", text[n.end():], re.I):
                    return [(f"{s[0]} support", s[2], s[3]) for s in SERVICES if s in (first, other)]
    return []


def _window(text: str, m: re.Match, before: int = 120, after: int = 120) -> str:
    lo, hi = max(0, m.start() - before), min(len(text), m.end() + after)
    while lo > 0 and not text[lo - 1].isspace():
        lo -= 1
    while hi < len(text) and not text[hi].isspace():
        hi += 1
    return text[lo:hi].strip()


def after_bid(ctx: Ctx, r: dict[str, Any]) -> bool:
    """A paper dated after the bid date could not be submitted with the bid."""
    m = re.match(r"(20\d{2}|19\d{2})-(\d{2})-(\d{2})", str(r.get("document_date") or ""))
    return bool(m) and date(*map(int, m.groups())) > (ctx.bid_date or date.today())


def _papers(ctx: Ctx, queries: list[str], limit: int = 25) -> tuple[list[dict[str, Any]], list[str]]:
    """Client papers the searches find, a client's confirmation before an order; none dated after the bid date."""
    seen: dict[str, dict[str, Any]] = {}
    failed = []
    asks = [{"q": q} for q in queries] + [{"q": queries[0], "type": t} for t in CONFIRMATIONS]
    for ask in asks:
        try:
            res = ctx.pms.get("search", limit=limit, **ask)
        except PMSError as error:
            failed.append(f"'{ask['q']}': {error}")
            continue
        for r in res.get("results") or []:
            if r.get("document_type") in CLIENT_PAPERS and not r.get("tender_id") and r.get("category") != "Tender":
                seen.setdefault(r["id"], r)
    out = [r for r in seen.values() if not after_bid(ctx, r)]
    return sorted(out, key=lambda r: PROOF_RANK.get(r.get("document_type"), 5)), failed


def _quoted(ctx: Ctx, r: dict[str, Any], find, bag: EvidenceBag, fact: str, supports: str) -> tuple[str, str] | None:
    """(evidence id, 'paper p.N') of the first page of the paper where ``find(page text)`` gives a quote."""
    try:
        meta, pages = ctx.doc(r["id"], pages=None)
    except PMSError:
        return None
    meta = {**r, **meta, "_id": r["id"], "client_name": r.get("client")}
    for n in sorted(pages):
        quote = find(pages[n])
        if quote:
            ev = bag.add_quote(meta, pages, quote, page=n, fact=f"{fact} in a {r.get('document_type')} of {r.get('client')}",
                               supports=supports, extracted_by="pattern")
            if ev:
                return ev, f"{r.get('document_type')} {r.get('file_name')} p.{n}"
    return None


def service_parts(ctx: Ctx, title: str, services: list, bag: EvidenceBag) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    parts, trace = [], {"services": []}
    for name, words, queries in services:
        label = f"{title}: {name}"

        def find(text: str) -> str | None:
            return next((_window(text, m) for m in words.finditer(text)
                         if not _NEGATED.search(text[max(0, m.start() - 80):m.start()])
                         and not _PROFILE.search(text[max(0, m.start() - 600):m.end() + 600])), None)
        papers, failed = _papers(ctx, queries)
        hits = []
        for r in papers:
            got = _quoted(ctx, r, find, bag, name, label)
            hits += [(got, r)] if got else []
            if len(hits) == MAX_PAPERS:
                break
        asked = ", ".join(f"'{q}'" for q in queries)
        trace["services"].append({"service": name, "queries": queries, "hits": [h[0][1] for h in hits], "unavailable": failed})
        if hits:
            confirmed = any(PROOF_RANK.get(r.get("document_type"), 5) <= 1 for _, r in hits)
            where = " | ".join(h[0][1] for h in hits)
            p = part(label, "other", PARTIAL, f"client papers name {name}: {where}. "
                     + ("At least one is the client's own confirmation" if confirmed else
                        "They are orders or agreements: the duty is shown, not that it was carried out")
                     + "; not every word of the condition is judged", [h[0][0] for h in hits], decided_by="rule",
                     gaps=[f"{name}: named in client papers, the full condition is not judged"],
                     fixable=[] if confirmed else [f"a client letter that confirms {name}"])
            p["unchecked_condition"] = name  # never Meets (policy.finalize)
            p["needs_review"] = [f"{name}: read the quoted client papers, no automatic check"]
        else:
            p = part(label, "other", UTV, (f"PMS did not answer the search for {failed[0][:160]}; run this row again" if failed else
                                           f"PMS searched for {asked}: no client paper dated up to the bid date shows this service in its "
                                           "own words"), decided_by="none", gaps=[f"{name}: not shown in PMS"],
                     fixable=[f"a client letter that confirms {name}"])
            p["needs_review"] = [f"{name}: not shown, condition not checked automatically"]
        parts.append(p)
    return parts, trace


# ------------------------------------------------------------------------------- hosting from a graded data centre

# 'Tier 3 / Tier 4', 'Tier-III / IV': either one will do, so only the lower grade is stated
_GRADE = re.compile(r"\btier[\s\-–]*(iv|iii|ii|i|[1-4])\b(?:\s*(?:/|\bor\b)\s*(?:tier[\s\-–]*)?(iv|iii|ii|i|[1-4])\b)?", re.I)
_NUM = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "1": 1, "2": 2, "3": 3, "4": 4}
_ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}
_DR = re.compile(r"\bDRC?\b|disaster", re.I)
_TOWN = re.compile(r"\W*(?:cit(?:y|ies)|towns?|locations?|places?)\b", re.I)  # 'a Tier-III city' is no data centre
_SITE = re.compile(r"data\s*cent(?:re|er)|\bDCs?\b|\bDRC?\b|disaster\s+recovery|co-?location", re.I)
# the bidder hosts the service there: not a certificate asked of a site on offer, not centres it must own
_BIDDER_HOSTS = re.compile(r"\b(?:bidder|vendor|tenderer|agency|service\s+provider)\b[^.;]{0,60}?\b(?:must|shall|should|will)\b"
                           r"[^.;]{0,30}?\bhost(?:s|ed|ing)?\b[^.;]{0,80}?\b(?:from|in|at)\b[^.;]{0,60}?\btier\b", re.I)
_HOSTED_BY = re.compile(r"\bhost(?:ed|ing)\b[^.;]{0,60}?\bby\s+(?:the\s+)?(?:successful\s+|selected\s+)?(?:bidder|vendor|tenderer|agency|service\s+provider)\b"
                        r"[^.;]{0,30}?\b(?:from|in|at)\b[^.;]{0,60}?\btier\b", re.I)  # 'hosted by the bidder', 'hosting shall be done by the bidder'
_INTENDS = re.compile(r"\b(?:intends?|proposes?|plans?|wishes)\b[^.;]{0,160}$", re.I)


def _sites(text: str) -> list[tuple[str, int, re.Match]]:
    """[(DC | DR, tier, match)]: each tier with the site named nearest before it, else right after it."""
    out = []
    for m in _GRADE.finditer(text):
        if _TOWN.match(text, m.end()):
            continue
        before = list(_SITE.finditer(text[max(0, m.start() - 60):m.start()]))
        after = _SITE.search(text[m.end():m.end() + 30])
        site = before[-1].group(0) if before else after.group(0) if after else None
        if site:
            out.append(("DR" if _DR.search(site) else "DC", min(_NUM[g.lower()] for g in m.groups() if g), m))
    return out


def graded_hosting_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """[] unless the row says the bidder must host from a data centre of a tier; else one part, at most Partially Meets."""
    if not (_BIDDER_HOSTS.search(crit.get("requirement") or "") or _HOSTED_BY.search(crit.get("requirement") or "")):
        return []
    asked: dict[str, int] = {}
    for site, tier, _ in _sites(crit["requirement"]):
        asked[site] = max(tier, asked.get(site, 0))
    if not asked:
        return []
    label = "Past hosting from a data centre of the tier asked"
    want = ", ".join(f"{s} at Tier {_ROMAN[t]}" + ("" if t == 4 else " or higher") for s, t in sorted(asked.items()))
    papers, failed = _papers(ctx, [f"Tier {_ROMAN[t]} data center hosting" for t in sorted(set(asked.values()), reverse=True)])
    shown: dict[str, list[tuple[str, str]]] = {}
    for r in papers:
        for site, tier in asked.items():
            def find(text: str, site=site, tier=tier) -> str | None:
                return next((_window(text, g, 140, 60) for s, t, g in _sites(text) if s == site and t >= tier
                             and not _INTENDS.search(text[max(0, g.start() - 200):g.start()])
                             and not _NEGATED.search(text[max(0, g.start() - 80):g.start()])), None)
            if len(shown.get(site, [])) < 2 and (got := _quoted(ctx, r, find, bag, f"{site} at the tier asked", label)):
                shown.setdefault(site, []).append(got)
    certs = "the data centre's tier certificates and the DC / DR addresses"
    if not shown and failed:
        return [part(label, "other", UTV, f"PMS did not answer the search for {failed[0][:160]}; run this row again", decided_by="none",
                     gaps=["client papers not searched"])]
    if not shown:
        return [part(label, "other", UTV, f"no client paper dated up to the bid date states hosting at the tier asked ({want})",
                     decided_by="rule", gaps=["hosting at the tier asked not shown"], fixable=[certs])]
    missing = [s for s in asked if s not in shown]
    where = "; ".join(f"{s}: {', '.join(w for _, w in v)}" for s, v in sorted(shown.items()))
    p = part(label, "other", PARTIAL, f"client papers state hosting at the tier asked ({want}): {where}"
             + (f"; {' and '.join(missing)} not shown" if missing else "") + ". They show what was contracted for that client; "
             "the certificate of the site itself is not in PMS", list(dict.fromkeys(i for v in shown.values() for i, _ in v)),
             decided_by="rule", gaps=["tier certificate of the hosting site not in PMS"], fixable=[certs])
    p["unchecked_condition"] = "tier certificate of the hosting site"  # never Meets
    p["needs_review"] = ["confirm that this bid will use a site of the tier the client paper states, and that it is in India"]
    return [p]


# ------------------------------------------------------------------------- another company's product behind the bidder's

# the row accepts only the bidder's own product
_OWN_ONLY = re.compile(r"\bin-?\s?house\b|\bno\s+partner\b|\b(?:third[\s-]*party|outsourced|partner)\b[^.;]{0,80}?\b(?:not|no)\b[^.;]{0,30}?"
                       r"\b(?:accept|allow|permit)\w*|\b(?:from|of)\s+(?:one|a)\s+single\s+company\b|\bbidder\b[^.;]{0,40}?\b(?:must|shall|should)\s+(?:itself\s+|himself\s+)?be\s+"
                       r"(?:an?\s+|the\s+)?(?:OEM|original\s+(?:equipment\s+manufacturer|software\s+developer))\b", re.I)
_COMPANY = r"(?:M/[sS]\.?\s*)?([A-Z][\w&]*(?:\s+[A-Z][\w&]*){0,4}?\s+(?:Pvt|Private|Ltd|Limited|LLP|Inc)\b\.?(?:\s*(?:Ltd|Limited)\b\.?)?)"
_LABEL = r"(?:Provider|Vendor|OEM|Manufacturer)"
_WORDS = r"((?:[A-Za-z][\w-]*[ \t]+){1,5}?)"
# 'Switch Solution Provider - North Systems Pvt Ltd', 'Name of OEM of the ticket machine: North Systems Pvt Ltd'
_MEANS = r"['’\"”]?\s*(?:[—–:\-]+|means|is|=)\s*"
_PROVIDER = (re.compile(r"(?<![\w-])" + _WORDS + _LABEL + _MEANS + _COMPANY),
             re.compile(_LABEL + r"[ \t]+(?:of|for)[ \t]+(?:the[ \t]+)?((?:[A-Za-z][\w-]*[ \t]*){1,5}?)\s*[—–:\-]+\s*" + _COMPANY))
_LABEL_CELL = re.compile(r"^\W*(?:name\s+of\s+(?:the\s+)?)?" + _LABEL + r"\W*$", re.I)


def _providers(text: str) -> list[tuple[str, str, int, int]]:
    """[(product words, company, start, end)] a page states as a label or in a table column headed OEM / Vendor / Provider."""
    out = [(m.group(1), m.group(2), m.start(), m.end()) for rx in _PROVIDER for m in rx.finditer(text)]
    column, at = None, 0
    for line in text.splitlines(keepends=True):
        cells = line.split("|")
        if len(cells) < 3 and column is not None and "|" not in line:
            column = None
        head = next((n for n, c in enumerate(cells) if _LABEL_CELL.match(c)), None) if len(cells) >= 2 else None
        if head is not None:
            column = head
        elif column is not None and column < len(cells) and (m := re.search(_COMPANY, cells[column])):
            out.append((" ".join(c for n, c in enumerate(cells) if n != column), m.group(1), at, at + len(line.rstrip())))
        at += len(line)
    return out


_NO_PRODUCT = set("solution solutions service services software platform application system systems project technology implementation managed cloud "
                  "internet name with from this that bidder company product products provider vendor their other both must shall should".split())


# rows that can be about the product offered (never past work, money, staff or registrations)
_PRODUCT_ROWS = {"product_ownership", "own_or_oem", "oem_authorisation", "letter_if_applicable", "certification", "declaration", "other"}


def _named_providers(ctx: Ctx) -> list[tuple[dict[str, Any], list[tuple[str, str]]]]:
    """The client papers that name a provider / vendor / OEM: [(paper, [(product words, company)])]; read once per tender."""
    if ctx.named_providers is None:
        papers, failed = _papers(ctx, ["solution provider", "OEM", "vendor"], limit=100)
        if failed:  # not remembered: an unanswered search is no proof that nobody else is named
            raise PMSError("; ".join(failed)[:300])
        ctx.named_providers = []
        for r in papers:
            try:
                pages = ctx.doc(r["id"], pages=None)[1]
            except PMSError:
                continue
            named = [(w, " ".join(c.split())) for t in pages.values() for w, c, _, _ in _providers(t)]
            if named:
                ctx.named_providers.append((r, named))
    return ctx.named_providers


OWN_PRODUCT_SYSTEM = (
    "You read one condition of a tender and the name of a product. Decide whether the condition accepts ONLY a product that the bidder "
    "itself makes, developed or owns, so that offering another company's product would fail it. Not so when the bidder may offer a "
    "third party's product, needs only an authorisation from its maker, must only have supplied or implemented it, or must connect to "
    "it. Copy the words of the condition that say so. Reply with JSON {\"own_product_only\": true|false, \"words\": \"...\"}.")


def _own_product_asked(ctx: Ctx, crit: dict[str, Any], products: list[str]) -> bool:
    got = ctx.llm.json_call("own_product", OWN_PRODUCT_SYSTEM, f"Condition: {crit.get('requirement')}\nProduct: {', '.join(products)}",
                            max_tokens=200, section=crit.get("id")) if ctx.llm.enabled else None
    plain = [" ".join(re.findall(r"\w+", str(x).lower())) for x in ((got or {}).get("words") or "", crit.get("requirement") or "")]
    if (got or {}).get("own_product_only") is not True or len(plain[0].split()) < 3 or plain[0] not in plain[1]:
        return False
    # the demand must be about this product: 'own software ... . It is interfaced with the dispensers' asks nothing of the dispensers
    clauses = [" ".join(re.findall(r"\w+", x.lower())) for x in re.split(r"(?<=[a-z)])[.;]\s+", str(crit.get("requirement") or ""))]
    names = {w.lower() for p in products for w in p.split()}
    # its own clause, or the one just before ('Telemedicine platform: ... . Platforms taken from partners are not eligible')
    return any((plain[0] in c or c in plain[0]) and names & set((clauses[n - 1] + " " + c if n else c).split())
               for n, c in enumerate(clauses) if c)


def provider_not_searched(crit: dict[str, Any], error: Exception) -> list[dict[str, Any]]:
    """The client papers could not be searched for another provider: said on a row that accepts only the bidder's own product."""
    if not _OWN_ONLY.search(crit.get("requirement") or ""):
        return []
    p = part("Own product, not another company's", "product_ownership", UTV, "PMS did not answer the search for client papers that name another "
             f"company as the provider ({error}); run this row again", decided_by="none", gaps=["client papers not searched"])
    p["needs_review"] = ["WARNING: the check whether client papers name another company behind this product could not be made"]
    p["blocks"] = True
    return [p]


def other_provider_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """A row that accepts only the bidder's own product, and a client's paper that names ANOTHER company as the provider of
    that product: quoted as a warning, Unable to Verify. It never decides the row: whether that company counts as the
    bidder is for a person to say. [] when the row has no such condition or no paper names another provider."""
    whole = crit.get("requirement") or ""
    # only the clauses that ask for the bidder's own product: 'must integrate with an ATM switch' is another matter
    req = " ; ".join(x for x in re.split(r"(?<=[a-z)])[.;]\s+", whole.replace(":.", ":")) if _OWN_ONLY.search(x))
    asked = bool(req)
    legal = re.sub(r"\W+", " ", str((ctx.identity or {}).get("legal_name") or "")).lower().split()[:2]
    if not legal or not asked and not (ctx.llm.enabled and set(crit.get("check_types") or []) & _PRODUCT_ROWS):
        return []
    req = req or whole  # the rule sees no such demand: the model is asked below, if a paper names a provider at all

    def product_of(words: str, company: str) -> str:
        product = " ".join(dict.fromkeys(
            w for w in re.findall(r"[A-Za-z][\w-]*", words) if w.lower() not in _NO_PRODUCT
            and (len(w) >= 4 or (len(w) == 3 and w.isupper())) and re.search(rf"\b{re.escape(w)}", req, re.I)))
        return "" if re.sub(r"\W+", " ", company).lower().split()[:len(legal)] == legal else product

    papers = [(r, named) for r, named in _named_providers(ctx) if any(product_of(w, c) for w, c in named)]
    if papers and not asked and not _own_product_asked(ctx, crit, sorted({p for _, named in papers for w, c in named
                                                                         if (p := product_of(w, c))})):
        return []
    found: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for r, _ in papers:
        hit: list[tuple[str, str]] = []

        def find(text: str) -> str | None:
            for words, company, start, end in _providers(text):
                name = " ".join(company.split())
                if product := product_of(words, name):
                    hit[:] = [(product, re.sub(r"[.\s]+", " ", name).strip())]
                    lo, hi = max(0, start - 40), min(len(text), end + 40)
                    return text[lo:hi].split(" ", 1)[-1].rsplit(" ", 1)[0].strip()
            return None
        got = _quoted(ctx, r, find, bag, "another company named as provider", "Own product")
        if got:
            product, name = hit[0]
            key = next((k for k in found if set(k[0].lower().split()) & set(product.lower().split())
                        and k[1].split()[0].lower() == name.split()[0].lower()), (product, name))
            found.setdefault(key, []).append(got)
    parts = []
    for (product, name), got in found.items():
        warn = f"WARNING: {len(got)} client paper{'s' if len(got) > 1 else ''} name {name} as the provider of the {product.lower()}, and " \
               "this row accepts only the bidder's own product"
        p = part(f"Own product, not another company's: {product.lower()}", "product_ownership", UTV,
                 f"{warn} ({'; '.join(w for _, w in got[:3])}). If {name} does not count as the bidder, the condition is not met",
                 [i for i, _ in got[:3]], decided_by="rule", gaps=[f"the {product.lower()} is provided by {name} on past projects"],
                 fixable=[f"proof that the bidder itself owns the {product.lower()} offered, or the buyer's written consent"])
        p["needs_review"] = [f"{warn}: decide before bidding"]
        p["blocks"] = True  # neither met nor partly met until somebody says whether that company counts as the bidder
        parts.append(p)
    return parts
