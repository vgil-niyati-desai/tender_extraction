"""Criterion classification and the deterministic checks (entity, years, turnover, certificates, tax, presence,
personnel, declarations). Experience checks live in ``experience.py``."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import patterns as P
from .context import Ctx, EvidenceBag, part
from .policy import DNM, MEETS, PARTIAL, UTV
from .rules import certificate_verdict, gstin_pan_consistent, id_variants, turnover_verdict, years_in_business

CHECK_TYPES = ("legal_entity", "years_in_business", "turnover", "certification", "tax_registration", "local_presence",
               "personnel", "similar_experience", "compliance_experience", "declaration", "other")

CATEGORY_MAP = {
    "local_presence": "local_presence", "legal_entity": "legal_entity", "registration": "legal_entity",
    "turnover": "turnover", "financial": "turnover", "net_worth": "turnover", "financial_capacity": "turnover",
    "certification": "certification", "quality_certification": "certification",
    "tax_registration": "tax_registration", "personnel": "personnel", "manpower": "personnel",
    "experience_similar_works": "similar_experience", "experience": "similar_experience",
    "similar_works": "similar_experience", "past_experience": "similar_experience",
    "blacklisting_debarment": "declaration", "conflict_of_interest": "declaration", "declaration": "declaration",
    "undertaking": "declaration", "integrity_pact": "declaration", "bid_validity": "declaration",
    "years_in_business": "years_in_business",
}
_DECLARATION = re.compile(r"blacklist|debar|undertaking|declaration|affidavit|conflict of interest|"
                          r"(?:bids?|offer)\s+shall\s+remain\s+valid|validity of (?:the )?bids?|remain valid for", re.I)
_EXPERIENCE = re.compile(r"\bexperience\b", re.I)


def classify(criterion: dict[str, Any], ctx: Ctx | None = None) -> tuple[list[str], str]:
    """(check types, how): deterministic mapping first; the LLM only when the category says nothing."""
    cat = str(criterion.get("category") or "").lower()
    text = f"{criterion.get('title') or ''}. {criterion.get('requirement') or ''}"
    types: list[str] = []
    if cat == "spec_compliance" and _EXPERIENCE.search(text):
        types = ["compliance_experience"]
    elif cat in CATEGORY_MAP:
        types = [CATEGORY_MAP[cat]]
    elif _DECLARATION.search(text):
        types = ["declaration"]
    if types and types[0] in ("legal_entity",) and re.search(r"\d+\s*years?\s+(?:of\s+)?experience|experience of \d+",
                                                             text, re.I):
        types.append("similar_experience")
    if types and types[0] == "legal_entity" and re.search(r"in (?:existence|business|operation) for|since "
                                                          r"incorporation|years? (?:old|of existence)", text, re.I):
        types.append("years_in_business")
    if types:
        return types, "rule"
    if ctx is not None and ctx.llm.enabled:
        got = ctx.llm.json_call(
            "classify",
            "You classify one tender eligibility criterion into exactly one check type. Reply with JSON "
            '{"check_type": "<one of the allowed types>", "reason": "<short>"}.',
            f"Allowed types: {', '.join(CHECK_TYPES)}.\n\nCriterion title: {criterion.get('title')}\n"
            f"Requirement: {criterion.get('requirement')}\nEvidence required: {criterion.get('evidence_required')}",
            max_tokens=200, section=criterion.get("id"))
        if got and got.get("check_type") in CHECK_TYPES:
            return [got["check_type"]], "llm"
    return ["other"], "default"


# ---------------------------------------------------------------- legal entity / years in business

ENTITY_WORDS = [
    ("Private Limited Company", r"private\s+limited"), ("Public Limited Company", r"public\s+limited"),
    ("Sole Proprietorship", r"proprietor"), ("Partnership Firm", r"partnership\s+firm|\bpartnership\b(?!\s*\(llp)"),
    ("Limited Liability Partnership", r"\bLLP\b|limited liability partnership"),
    ("Company", r"registered under the companies act|\bcompany\b"),
]


def _allowed_entities(requirement: str) -> list[str]:
    found = [name for name, rx in ENTITY_WORDS[:-1] if re.search(rx, requirement, re.I)]
    return found or ([ENTITY_WORDS[-1][0]] if re.search(ENTITY_WORDS[-1][1], requirement, re.I) else [])


def _identity_docs(ctx: Ctx) -> dict[str, list[tuple[dict, dict[int, str]]]]:
    out: dict[str, list] = {"gst": [], "pan": [], "incorporation": []}
    for key, types in (("gst", ("GST Registration",)), ("pan", ("PAN Card",)), ("incorporation", ("Incorporation",))):
        for d in ctx.company_docs_of(*types):
            out[key].append(ctx.doc(d["id"]))
    return out


def check_legal_entity(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    requirement = crit.get("requirement") or ""
    allowed = _allowed_entities(requirement.split("With minimum")[0] if "With minimum" in requirement else requirement)
    docs = _identity_docs(ctx)
    entity, ids = None, []
    for meta, pages in docs["gst"]:
        for n, text in pages.items():
            g = P.gst_certificate(text)
            if g and g.get("constitution"):
                entity = entity or g["constitution"]
                ids.append(bag.add_quote(meta, pages, g["constitution_quote"], page=n, extracted_by="pattern",
                                         fact=f"GST registration: constitution of business is {g['constitution']}",
                                         supports="entity type"))
                break
    for meta, pages in docs["incorporation"]:
        for n, text in pages.items():
            m = re.search(r"Corporate Identity Number\s*:?\s*([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})", text)
            if m:
                cp = P.cin_parts(m.group(1)) or {}
                entity = entity or cp.get("type")
                ids.append(bag.add_quote(meta, pages, m.group(0), page=n, extracted_by="pattern",
                                         fact=f"MCA certificate of incorporation, CIN {m.group(1)} "
                                              f"({cp.get('type') or 'type unknown'}, registered {cp.get('year')})",
                                         supports="registration under Indian law", values={"cin": m.group(1), **cp}))
                ctx.identity.setdefault("cin", m.group(1))
            for inc in P.incorporation_dates(text):
                ids.append(bag.add_quote(meta, pages, inc["quote"], page=n, extracted_by="pattern",
                                         fact=f"originally incorporated on {inc['date'].isoformat()}",
                                         supports="registration under Indian law",
                                         values={"incorporated": inc["date"].isoformat()}))
                ctx.identity.setdefault("incorporated", inc["date"])
                break
    ids = [i for i in ids if i]
    if not ids:
        return part("Legal entity registered in India", "legal_entity", UTV, "no incorporation or registration "
                    "certificate with readable text found in PMS", gaps=["certificate of incorporation not found"])
    if not entity:
        return part("Legal entity registered in India", "legal_entity", PARTIAL, "registered, but the entity type is "
                    "not stated on the certificates read", ids)
    norm = entity.lower()
    ok = not allowed or any(a.lower().split()[0] in norm for a in allowed) or ("Company" in allowed and "company" in norm)
    if ok:
        return part("Legal entity registered in India", "legal_entity", MEETS,
                    f"{entity}, registered under the Companies Act (allowed: {', '.join(allowed) or 'any'})", ids)
    return part("Legal entity registered in India", "legal_entity", DNM,
                f"{entity} is not among the permitted entity types ({', '.join(allowed)})", ids, noncompliance=ids)


def check_years_in_business(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    text = crit.get("requirement") or ""
    m = re.search(r"(\d+)\s*years?", text)
    min_years = float((crit.get("numeric_rule") or {}).get("min_value") or (m.group(1) if m else 0) or 0)
    if not ctx.identity.get("incorporated"):
        check_legal_entity(ctx, crit, EvidenceBag("_scratch"))
    inc = ctx.identity.get("incorporated")
    if not inc or not ctx.bid_date or not min_years:
        return part("Years in business", "years_in_business", UTV, "incorporation date, bid date or minimum years "
                    "not available")
    for meta, pages in _identity_docs(ctx)["incorporation"] + _identity_docs(ctx)["pan"]:
        for n, t in pages.items():
            for d in P.incorporation_dates(t):
                if d["date"] == inc:
                    ev = bag.add_quote(meta, pages, d["quote"], page=n, extracted_by="pattern",
                                       fact=f"incorporated {inc.isoformat()}", supports="years in business")
                    verdict, why = years_in_business(inc, ctx.bid_date, min_years)
                    return part("Years in business", "years_in_business", verdict, why, [ev],
                                noncompliance=[ev] if verdict == DNM else None)
    return part("Years in business", "years_in_business", UTV, "incorporation date not found on a page")


# ---------------------------------------------------------------- turnover

def check_turnover(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    requirement = crit.get("requirement") or ""
    window, how = P.required_fy_window(requirement, ctx.bid_date)
    threshold = P.required_amount_inr(requirement, crit.get("numeric_rule"))
    average = bool(re.search(r"\baverage\b", requirement, re.I))
    parts = []
    if threshold is None:
        return [part("Turnover", "turnover", UTV, "turnover threshold could not be read from the requirement")]
    certs = []
    unread = []
    for d in ctx.company_docs_of("CA Certificate", "Financial Statement"):
        meta, pages = ctx.doc(d["id"])
        rows_found = False
        for n, text in pages.items():
            rows = P.turnover_table(text)
            if not rows:
                continue
            rows_found = True
            values, ev = {}, {}
            for r in rows:
                quote = r["quote"]
                eid = bag.add_quote(meta, pages, quote, page=n, extracted_by="pattern",
                                    fact=f"turnover FY {r['fy']}: ₹{r['amount']:,.0f}", supports=f"turnover FY {r['fy']}",
                                    values={"fy": r["fy"], "amount_inr": r["amount"]})
                if eid and r["fy"] not in values:
                    values[r["fy"]], ev[r["fy"]] = r["amount"], eid
            if values:
                certs.append({"name": meta.get("file_name"), "issued": P.parse_date(str(d.get("issue_date") or "")),
                              "values": values, "ev": ev, "doc_type": d.get("document_type")})
            break
        if not rows_found and "CA Certificate" in str(d.get("document_type")):
            unread.append((d, meta, pages))
    if ctx.llm.enabled and unread and not any(set(window) <= set(c["values"]) for c in certs):
        for d, meta, pages in unread[:3]:  # LLM fallback only for CA certificates the patterns could not read
            got = _llm_turnover(ctx, crit, meta, pages, bag)
            if got:
                certs.append(got)
    res = turnover_verdict(window, threshold, average, certs)
    by = "rule" if all(bag.items[int(i.split("/E")[1]) - 1]["extracted_by"] == "pattern" for i in res["evidence_ids"]) \
        else "rule+llm"
    label = f"{'Average' if average else 'Annual'} turnover >= ₹{threshold / 1e5:,.0f} lakh, FY {', '.join(window)} ({how})"
    parts.append(part(label, "turnover", res["verdict"], res["explanation"], res["evidence_ids"], decided_by=by,
                      gaps=res["gaps"], fixable=res["fixable"], noncompliance=res["noncompliance"], notes=res["notes"]))
    seg = re.search(r"\bfrom\s+((?:IT|ITeS|software|IT/Software|IT\s*/\s*ITeS)[\w /&-]*?)(?:\s+services|\s+business)?"
                    r"\s*[.;,]?$", requirement.strip(), re.I)
    if seg:
        parts.append(_turnover_segment(ctx, seg.group(1), bag))
    return parts


def _turnover_segment(ctx: Ctx, segment: str, bag: EvidenceBag) -> dict[str, Any]:
    """'from IT/Software services': the tender asks for the MoA as proof; look for a software object clause."""
    name = f"Turnover is from {segment} services"
    for d in ctx.company_docs_of("Memorandum of Association"):
        meta, pages = ctx.doc(d["id"], max_chars=20000)
        for n, text in sorted(pages.items()):
            m = re.search(r"(?:^|\n)\s*\d+\.\s*To\s+(?:engage|carry)[^\n]*(?:\n[^\n]*){0,2}", text, re.I)
            if m and re.search(r"software", m.group(0), re.I):
                ev = bag.add_quote(meta, pages, m.group(0).strip(), page=n, extracted_by="pattern",
                                   fact="MoA main object: software business", supports=name)
                if ev:
                    return part(name, "turnover", MEETS, "the MoA's main object is software business (the tender "
                                "names the MoA as the proof); the CA certificates do not split turnover by segment",
                                [ev], notes=["CA certificates give total turnover, not a segment split"])
    return part(name, "turnover", UTV, "no MoA object clause or CA segment split showing software services found",
                gaps=["turnover by segment not evidenced"], fixable=["CA certificate stating IT/software turnover, or "
                                                                     "the MoA object clause"])


def _llm_turnover(ctx: Ctx, crit: dict, meta: dict, pages: dict[int, str], bag: EvidenceBag) -> dict | None:
    text = "\n\n".join(f"=== Page {n} ===\n{t[:6000]}" for n, t in sorted(pages.items()))
    got = ctx.llm.json_call(
        "extract_turnover",
        "You read a Chartered Accountant certificate or financial statement and list the annual turnover per "
        "financial year exactly as printed. Reply with JSON {\"rows\": [{\"fy\": \"2022-23\", \"amount_inr\": "
        "123456.0, \"quote\": \"<verbatim text from the page that shows the year and the amount>\", \"page\": 1}]}. "
        "Use only figures labelled turnover / revenue from operations. No rows if none are printed.",
        f"Document: {meta.get('file_name')}\n\n{text}", max_tokens=1200, section=crit.get("id"))
    if not got:
        return None
    values, ev = {}, {}
    for r in got.get("rows") or []:
        m = re.match(r"(20\d{2})\s*[-–]\s*(?:20)?(\d{2})", str(r.get("fy") or ""))
        try:
            amount = float(r.get("amount_inr"))
        except (TypeError, ValueError):
            continue
        if not m or not P.fy_start(m.group(1), m.group(2)):
            continue
        fy = P.fy_label(int(m.group(1)))
        eid = bag.add_quote(meta, pages, str(r.get("quote") or ""), page=r.get("page"), extracted_by="llm",
                            fact=f"turnover FY {fy}: ₹{amount:,.0f}", supports=f"turnover FY {fy}",
                            values={"fy": fy, "amount_inr": amount})
        if eid and fy not in values:
            values[fy], ev[fy] = amount, eid
    if not values:
        return None
    return {"name": meta.get("file_name"), "issued": None, "values": values, "ev": ev}


# ---------------------------------------------------------------- certificates

def _required_certs(crit: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    out = []
    texts = [c.get("type") or "" for c in crit.get("certifications") or []] or [crit.get("requirement") or ""]
    for t in texts:
        for m in P.ISO_STD.finditer(t):
            out.append((m.group(1), m.group(2), m.group(0)))
        if not P.ISO_STD.search(t):
            m = re.search(r"ISO\s*(?:/\s*IEC\s*)?(\d{4,5}(?:-\d)?)", t)
            if m:
                out.append((m.group(1), None, m.group(0)))
    seen, uniq = set(), []
    for fam, ver, label in out:
        if (fam, ver) not in seen:
            seen.add((fam, ver))
            uniq.append((fam, ver, label))
    return uniq


def check_certification(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    required = _required_certs(crit)
    if not required:
        return [part("Certification", "certification", UTV, "the required certificate could not be read from the "
                     "requirement")]
    held: list[dict[str, Any]] = []
    for d in ctx.company_docs_of("ISO", "Certificate"):
        if d.get("category") != "Certifications":
            continue
        label = f"{d.get('file_name')} {d.get('certificate_number')}"
        if not any(fam.split("-")[0] in label for fam, _, _ in required):
            continue
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            facts = P.certificate_facts(text)
            for std in facts["standards"]:
                dates = facts["dates"]
                end = (dates.get("recertification_due") or dates.get("expiry") or {}).get("date")
                surv = (dates.get("surveillance_or_expiry") or {}).get("date")
                if end is None and surv is not None:
                    end = surv
                held.append({"family": std["family"], "version": std["version"], "valid_until": end,
                             "surveillance": surv if surv != end else None,
                             "issued": (dates.get("issued") or {}).get("date"),
                             "certificate_number": facts["certificate_number"], "meta": meta, "pages": pages,
                             "page": n, "std_quote": std["quote"], "facts": facts, "doc": d})
            break
    parts = []
    for fam, ver, label in required:
        res = certificate_verdict(fam, ver, held, ctx.bid_date or date.today())
        ids, nc = [], []
        chosen = res["chosen"]
        if chosen:
            ids = _cert_evidence(chosen, bag, label)
            for h in res["noncompliance"]:
                nc += _cert_evidence(h, bag, label)
        gaps, fixable = [], []
        if res["verdict"] == UTV:
            gaps.append(f"{label} certificate not found in PMS")
            fixable.append(f"upload the current {label} certificate to PMS")
        if res["verdict"] == DNM:
            fixable.append(f"renewed {label} certificate valid on the bid date")
        parts.append(part(label, "certification", res["verdict"], res["explanation"], ids, gaps=gaps, fixable=fixable,
                          noncompliance=nc, notes=res["notes"]))
    return parts


def _cert_evidence(h: dict[str, Any], bag: EvidenceBag, label: str) -> list[str]:
    meta, pages, n, facts = h["meta"], h["pages"], h["page"], h["facts"]
    ids = [bag.add_quote(meta, pages, h["std_quote"], page=n, extracted_by="pattern",
                         fact=f"certificate to {h['std_quote']}", supports=label)]
    if facts.get("certificate_number_quote"):
        ids.append(bag.add_quote(meta, pages, facts["certificate_number_quote"], page=n, extracted_by="pattern",
                                 fact=f"certificate number {facts['certificate_number']}", supports=label))
    for key in ("issued", "surveillance_or_expiry", "recertification_due", "expiry"):
        d = facts["dates"].get(key)
        if d and d.get("date"):
            label_text = " ".join(d["label_quote"].split())
            ids.append(bag.add_quote(meta, pages, d["date_quote"], page=n, extracted_by="pattern",
                                     fact=f"'{label_text}' = {d['date'].isoformat()} (certificate date table)",
                                     supports=label, values={key: d["date"].isoformat()}))
    return [i for i in ids if i]


# ---------------------------------------------------------------- tax registration, local presence, IDs

def _gst_cert(ctx: Ctx) -> tuple[dict, dict[int, str], int, dict] | None:
    best = None
    for d in ctx.company_docs_of("GST Registration"):
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            g = P.gst_certificate(text)
            if g:
                issued = P.parse_date(str(d.get("issue_date") or "")) or date.min
                if best is None or issued > best[4]:
                    best = (meta, pages, n, g, issued)
    return best[:4] if best else None


def check_tax_registration(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    text = f"{crit.get('requirement')} {crit.get('evidence_required')}"
    parts = []
    if re.search(r"\bGST", text):
        got = _gst_cert(ctx)
        if not got:
            parts.append(part("GST registration", "tax_registration", UTV, "no GST registration certificate found",
                              gaps=["GST certificate not in PMS"], fixable=["upload the GST REG-06 certificate"]))
        else:
            meta, pages, n, g = got
            ids = [bag.add_quote(meta, pages, g["gstin_quote"], page=n, extracted_by="pattern",
                                 fact=f"GSTIN {g['gstin']} (GST REG-06)", supports="GST registration",
                                 values={"gstin": g["gstin"]})]
            if g.get("validity_quote"):
                ids.append(bag.add_quote(meta, pages, g["validity_quote"], page=n, extracted_by="pattern",
                                         fact=f"valid from {g['validity']['from']} to {g['validity']['to']}",
                                         supports="GST registration"))
            if g.get("type_quote"):
                ids.append(bag.add_quote(meta, pages, g["type_quote"], page=n, extracted_by="pattern",
                                         fact=f"type of registration: {g['type']}", supports="GST registration"))
            ctx.identity["gstin"] = g["gstin"]
            to = (g.get("validity") or {}).get("to", "")
            end = P.parse_date(to)
            if end and ctx.bid_date and end < ctx.bid_date:
                parts.append(part("GST registration", "tax_registration", DNM, f"GST registration valid only to {to}",
                                  ids, noncompliance=ids))
            else:
                parts.append(part("GST registration", "tax_registration", MEETS,
                                  f"registered under GST, GSTIN {g['gstin']}, valid from {g.get('validity', {}).get('from')} "
                                  f"to {to or 'not stated'}", ids,
                                  notes=["active status on the GST portal on the bid date is not checked"]))
    if re.search(r"\bPAN\b", text):
        parts.append(_pan_part(ctx, bag))
    return parts or [part("Tax registration", "tax_registration", UTV, "tax registration type not recognised")]


def _pan_part(ctx: Ctx, bag: EvidenceBag) -> dict[str, Any]:
    for meta, pages in _identity_docs(ctx)["pan"]:
        for n, text in pages.items():
            p = P.pan_from_card(text)
            if p:
                ctx.identity["pan"] = p["pan"]
                ev = bag.add_quote(meta, pages, p["quote"], page=n, extracted_by="pattern", fact=f"PAN {p['pan']}",
                                   supports="PAN")
                return part("PAN", "tax_registration", MEETS, f"e-PAN card {p['pan']}", [ev])
    return part("PAN", "tax_registration", UTV, "PAN card not found", gaps=["PAN card not in PMS"])


def check_local_presence(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    requirement = crit.get("requirement") or ""
    states = [s for s in P.STATES if re.search(rf"\b{re.escape(s)}\b", requirement, re.I)]
    radius = re.search(r"(\d+)\s*km\s+(?:from|of)\s+([A-Z][A-Za-z]+)", requirement)
    ids, found_states = [], set()
    got = _gst_cert(ctx)
    if got:
        meta, pages, n, g = got
        if g.get("state_quote"):
            ids.append(bag.add_quote(meta, pages, g["state_quote"], page=n, extracted_by="pattern",
                                     fact=f"GST principal place of business in {g['state']}", supports="office location"))
            found_states.add(g["state"].title())
        code = P.STATE_CODES.get(g["gstin"][:2])
        ids.append(bag.add_quote(meta, pages, g["gstin_quote"], page=n, extracted_by="pattern",
                                 fact=f"GSTIN state code {g['gstin'][:2]} = {code}", supports="office location"))
        if code:
            found_states.add(code)
    for d in ctx.company_docs_of("ISO Certificate")[:1]:
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            for sm in P.state_mentions(text)[:1]:
                ids.append(bag.add_quote(meta, pages, sm["quote"], page=n, extracted_by="pattern",
                                         fact=f"registered address on the ISO certificate is in {sm['state']}",
                                         supports="office location"))
                found_states.add(sm["state"])
    ids = [i for i in ids if i]
    hit = [s for s in states if s in found_states]
    if hit:
        return part("Office within the required area", "local_presence", MEETS,
                    f"registered office / principal place of business in {', '.join(hit)}", ids)
    if radius and ids:
        return part("Office within the required area", "local_presence", UTV,
                    f"office found in {', '.join(sorted(found_states))}; distance to {radius.group(2)} not computed",
                    ids, gaps=["office distance not verified"])
    return part("Office within the required area", "local_presence", UTV, "no office address found in PMS",
                ids, gaps=["office address proof not found"])


def id_crosscheck(ctx: Ctx) -> list[str]:
    """GSTIN / CIN printed on company documents vs the issuing authority's certificate; GSTIN vs PAN."""
    if "gstin" not in ctx.identity:
        got = _gst_cert(ctx)
        if got:
            ctx.identity["gstin"] = got[3]["gstin"]
    if "pan" not in ctx.identity:
        for meta, pages in _identity_docs(ctx)["pan"]:
            for text in pages.values():
                p = P.pan_from_card(text)
                if p:
                    ctx.identity["pan"] = p["pan"]
    company_ids = {d["id"] for d in ctx.company_docs()}
    gst_mentions, cin_mentions = [], []
    for (doc_id, _, _), (meta, pages) in list(ctx._docs.items()):
        if doc_id not in company_ids:
            continue
        for n, text in pages.items():
            for m in P.gstin_mentions(text):
                gst_mentions.append({**m, "file_name": meta.get("file_name"), "page": n})
            for m in P.cin_mentions(text):
                cin_mentions.append({**m, "file_name": meta.get("file_name"), "page": n,
                                     "where": "certificate body" if "Corporate Identity" in m["quote"] else "letterhead"})
    flags = []
    gstin, pan, cin = ctx.identity.get("gstin"), ctx.identity.get("pan"), ctx.identity.get("cin")
    if gstin:
        flags += id_variants(gstin, gst_mentions, "GSTIN")
    if gstin and pan and not gstin_pan_consistent(gstin, pan):
        flags.append(f"GSTIN {gstin} does not embed PAN {pan}")
    if cin:
        flags += id_variants(cin, cin_mentions, "CIN")
        listed = {m["value"] for m in cin_mentions if m["value"][1:] == cin[1:] and m["value"] != cin}
        if listed:
            ctx.identity["cin_current"] = sorted(listed)[0]
    ctx.id_flags = flags
    return flags


# ---------------------------------------------------------------- personnel

ROLE_KEYWORDS = [
    (r"develop|programm|software engineer", ["DEVELOPER"]),
    (r"\bQA\b|quality assurance|test", ["TEST", "QA"]),
    (r"support", ["SUPPORT"]),
    (r"project manager", ["PROJECT MANAGER"]),
    (r"designer|UI|UX", ["DESIGNER"]),
    (r"business analyst", ["BUSINESS ANALYST"]),
    (r"database|DBA", ["DATABASE"]),
    (r"network", ["NETWORK"]),
    (r"security", ["SECURITY"]),
]


def check_personnel(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    roles = [(p.get("role"), p.get("count")) for p in crit.get("personnel") or [] if p.get("role")]
    if not roles:
        roles = [(crit.get("requirement") or "technical staff", None)]
    stats = ctx.pms.get("staff_stats")
    by_company = dict((c, n) for c, n in stats.get("by_company") or [])
    company = "VGIL" if "VGIL" in by_company else None
    parts = []
    for role, count in roles:
        kws = next((k for rx, k in ROLE_KEYWORDS if re.search(rx, role, re.I)), None)
        if not kws:
            parts.append(part(role, "personnel", UTV, f"no designation mapping for '{role}'"))
            continue
        total, sample = 0, []
        for kw in kws:
            res = ctx.pms.get("staff", designation=kw, company=company)
            total += int(res.get("count") or 0)
            sample += [s.get("designation") for s in (res.get("staff") or [])[:200]]
        designations = sorted({s for s in sample if s})
        ev = bag.add_record("staff", f"PMS staff register ({company or 'all companies'}): {total} people with "
                            f"designation containing {' / '.join(kws)}",
                            fact=f"{total} {role} on the staff register ({', '.join(designations[:6])})",
                            supports=role, values={"count": total, "designations": designations[:20]})
        need = int(count) if isinstance(count, (int, float)) and count else 1
        if total >= need:
            parts.append(part(role, "personnel", MEETS, f"{total} on the staff register (needed {need})", [ev]))
        else:
            parts.append(part(role, "personnel", UTV if total == 0 else PARTIAL,
                              f"only {total} found on the staff register (needed {need})", [ev] if total else [],
                              gaps=[f"{role}: staff register shows {total}"]))
    payroll = []
    for d in ctx.company_docs_of("PF Return", "ECR"):
        m = re.search(r"\((\d+)\s+members\)", str(d.get("file_name") or ""))
        if m:
            payroll.append((d, int(m.group(1))))
    if payroll:
        d, members = max(payroll, key=lambda x: str(x[0].get("issue_date") or ""))
        ev = bag.add_record("company", f"{d['file_name']} (issued {d.get('issue_date')})",
                            fact=f"EPF ECR return lists {members} members", supports="staff on payroll",
                            meta={**d, "_id": d["id"]}, values={"epf_members": members})
        staff_total = by_company.get(company) if company else None
        note = (f"EPF ECR shows {members} members against {staff_total} {company} people on the PMS staff register: "
                "the payroll list to submit must reconcile the two") if staff_total and staff_total > members * 1.5 else None
        for p in parts:
            if p["verdict"] == MEETS:
                p["evidence_ids"].append(ev)
                if note:
                    p["notes"].append(note)
                    p["explanation"] += f"; caveat: EPF ECR return lists {members} members vs {staff_total} {company} " \
                                        "staff on the register (the payroll list must reconcile them)"
    return parts


# ---------------------------------------------------------------- declarations

def check_declaration(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> tuple[list[dict[str, Any]], list[str]]:
    text = f"{crit.get('title')} {crit.get('requirement')}"
    findings = []
    if re.search(r"blacklist|debar", text, re.I):
        hits = []
        for q in ("blacklisted", "debarred"):
            res = ctx.pms.get("search", q=q, limit=25)
            for r in res.get("results") or []:
                if r.get("document_type") not in ("Tender Document", "Technical Proposal", "Submitted Bid", "Corrigendum") \
                        and r.get("category") != "Tender":
                    hits.append(r)
        kinds = sorted({str(h.get("document_type")) for h in hits})
        findings.append("PMS search ('blacklisted', 'debarred') found no blacklisting or debarment order against "
                        "the company" + (f"; non-tender documents mentioning the words: {', '.join(kinds)}" if hits else ""))
    lib = ctx.pms.get("library", q=crit.get("title") or "declaration")
    items = lib.get("results") or lib.get("items") or lib.get("library") or []
    if items:
        first = items[0]
        findings.append(f"proposal library has a reusable text for this: {first.get('title') or first.get('heading') or first.get('id')}")
    p = part(crit.get("title") or "Declaration", "declaration", UTV,
             "a self-declaration item: PMS cannot prove it; the bidder declares it", decided_by="rule",
             notes=findings)
    return [p], findings
