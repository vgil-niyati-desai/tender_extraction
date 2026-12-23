"""A made-up company, its papers and a made-up, honest judge for the reader tests: no model, no network, no real paper (after the independent review of 23 Dec 2026)."""
from __future__ import annotations

import re
from datetime import date

from backend.app.qualify import pipeline
from backend.app.qualify.context import Ctx

BID = date(2026, 11, 20)
NAME = "ZENVARA SOFTWARE LIMITED"


def D(i, t, f, pages, **k):
    return {"id": i, "document_type": t, "file_name": f, "_pages": pages if isinstance(pages, dict) else {1: pages}, **k}


def iso(fam, ver, issued="12/01/2025", exp="11/01/2028", scope="Design, development, implementation and maintenance of software", holder=NAME, i=None):
    return D(i or f"iso{fam}", "ISO Certificate", f"ISO {fam}.pdf",
             f"This is to certify that the Management System of\n{holder}\nPlot 4, Baner Road, Pune 411045, Maharashtra, India\n"
             f"has been found to conform to ISO/IEC {fam}:{ver}\nScope: {scope}\nCertificate No: ZX-{fam}-77\n"
             f"Date of initial registration: {issued}\nIssue Date: {issued}\nExpiry Date: {exp}\n", category="Certifications", certificate_number=f"ZX-{fam}-77")


def statement(y, pat="4,10,00,000", issued=None):
    return D(f"fs{y}", "Financial Statement", f"Financial Statement {y-1}-{y}.pdf",
             f"{NAME}\nStatement of Profit and Loss for the year ended 31st March {y}\nAudited\nUDIN: {y % 100}123456ABCDEF1234\n",
             issue_date=issued or f"{y}-09-05")


CA_TURNOVER = D("ca", "CA Certificate", "CA Turnover Certificate.pdf",
    f"TO WHOM IT MAY CONCERN\nWe certify the annual turnover of {NAME} as under:\nFinancial Year | Turnover (Rs.)\n"
    "2021-22 | 38,00,00,000\n2022-23 | 42,00,00,000\n2023-24 | 58,00,00,000\n2024-25 | 61,00,00,000\n2025-26 | 70,00,00,000\nUDIN: 26123456ABCDEF1234\n", issue_date="2026-08-01")
CA_NW = D("canw", "CA Certificate", "CA Net Worth Certificate.pdf",
    "\n".join(f"Net worth as on 31st March, {y} {a}" for y, a in ((2024, "22,00,00,000"), (2025, "25,00,00,000"), (2026, "29,00,00,000"))) + "\n", issue_date="2026-08-01")
CA_PAT = D("capat", "CA Certificate", "CA Profit Certificate.pdf",
    "Particulars\n2023-24 2024-25 2025-26\nNet Profit After Tax\n4,10,00,000\n5,20,00,000\n6,90,00,000\n", issue_date="2026-08-01")
GST = D("gst", "GST Registration Certificate", "GST.pdf",
    f"Form GST REG-06\nRegistration Certificate\nRegistration Number : 27AABCZ1234F1Z5\nLegal Name {NAME}\nConstitution of Business Public Limited Company\n"
    "State : Maharashtra\nDate of Validity From 01/07/2017 To Not Applicable\nType of Registration Regular\n", issue_date="2024-02-01")
INC = D("inc", "Incorporation Certificate", "Incorporation.pdf",
    f"Certificate of Incorporation\nCorporate Identity Number : U72200MH2008PLC123456\n{NAME}\nDate of Incorporation: 14/02/2008\nRegistered office: Plot 4, Baner Road, Pune 411045, Maharashtra.\n")
PAN = D("pan", "PAN Card", "PAN.pdf", "INCOME TAX DEPARTMENT\nPermanent Account Number\nAABCZ1234F\n")
CMMI = D("cmmi", "CMMI Certificate", "CMMI L5.pdf", f"{NAME}\nCMMI DEV Maturity Level 5\nDate of issue 10/03/2025\nCertificate Expiry 09/03/2028\nCMMI Institute Lead Appraiser\n", category="Certifications")
UDYAM = D("udy", "Udyam Registration Certificate", "Udyam.pdf", "UDYAM-MH-26-0012345\nTYPE OF ENTERPRISE\n2025-26 Medium 01/04/2025\n2026-27 Medium 01/04/2026\n")
ITRS = [D(f"itr{y}", "Income Tax Return", f"ITR AY {y}-{y%100+1}.pdf", f"Assessment Year {y}-{y%100+1}\nDate of filing : 25-Sep-{y}\nIncome tax return acknowledgement") for y in (2024, 2025, 2026)]
EPF = D("epf", "PF Return (ECR)", "EPF ECR wage month Oct 2026 (310 members).pdf", "Electronic challan cum return", issue_date="2026-11-10")
EPFR = D("epfr", "PF Registration", "PF code.pdf", "Provident Fund code MHBAN0012345000", certificate_number="MHBAN0012345000")
ESIR = D("esir", "ESIC Registration", "ESIC.pdf", "ESI code 33000123450001001", certificate_number="33000123450001001")
BR = D("br", "Board Resolution", "Board Resolution.pdf", "RESOLVED THAT Mr A be authorised to sign tenders")
SOLV = D("solv", "Solvency Certificate", "Bank solvency.pdf", "State Union Bank\nSolvency certificate of Rs. 15,00,00,000 dated 04/05/2026", issue_date="2026-05-04")
COMPANY = [CA_TURNOVER, CA_NW, CA_PAT, GST, INC, PAN, CMMI, UDYAM, *ITRS, EPF, EPFR, ESIR, BR, SOLV, iso("9001", "2015"), iso("27001", "2022"), iso("20000-1", "2018"),
           *[statement(y) for y in (2022, 2023, 2024, 2025, 2026)]]


class PMS:
    def __init__(self, docs=None, projects=(), staff=None, by_company=(("VGIL", 420),)):
        self.company, self.projects_, self.staff = list(COMPANY if docs is None else docs), list(projects), staff or {}
        self.by = by_company
        self.all = {d["id"]: d for d in self.company + [d for p in self.projects_ for d in p["documents"]]}

    def pub(self, d): return {k: v for k, v in d.items() if k != "_pages"}

    def get(self, cmd, **a):
        if cmd == "company": return {"company_documents": [self.pub(d) for d in self.company]}
        if cmd == "projects": return {"projects": [{**p, "documents": [self.pub(d) for d in p["documents"]]} for p in self.projects_]}
        if cmd == "project":
            p = next(p for p in self.projects_ if p["id"] == a["id"]); return {**p, "documents": [self.pub(d) for d in p["documents"]]}
        if cmd == "doc":
            d = self.all[a["id"]]; return {"document": self.pub(d), "pages_available": sorted(d["_pages"]), "pages": {str(k): v for k, v in d["_pages"].items()}}
        if cmd == "staff_stats": return {"by_company": [list(x) for x in self.by]}
        if cmd == "staff":
            got = self.staff.get(a.get("designation") or a.get("cert") or "", []); return {"count": len(got), "staff": got}
        return {"results": []}


class Off:
    enabled, judge_model, unguarded = False, "none", "test of the rules alone"
    def json_call(self, *a, **k): return None


def row(req, category="", title="", evidence="", **k):
    return {"id": k.pop("id", "PQ-1"), "requirement": req, "category": category, "title": title, "evidence_required": evidence, "stage": "bid", **k}


def judge_row(crit, pms=None, llm=None, bid=BID, tender=None):
    ctx = Ctx(pms or PMS(), llm or Off(), bid, tender or {"title": "Implementation of ERP software"})
    ctx.rows = [crit]
    try: pipeline.checks.id_crosscheck(ctx)
    except Exception: pass
    return pipeline.evaluate(ctx, crit)


def project(pid, title, client, wo, cc, wo_date="10/04/2023", cc_date="20/06/2025", start="2023-04-10", end="2025-06-20", cc_type="Completion Certificate", **k):
    docs = []
    iso_ = lambda s: "-".join(reversed(s.split("/")))
    if wo: docs.append(D(f"{pid}wo", "Work Order", f"{pid} work order.pdf", f"{client}\nWork Order No. {pid}/77 dated {wo_date}\nTo {NAME}\n{wo}\n", document_date=iso_(wo_date), _facts=[wo]))
    if cc: docs.append(D(f"{pid}cc", cc_type, f"{pid} completion.pdf", f"{client}\nDate: {cc_date}\nTO WHOM IT MAY CONCERN\nThis is to certify that {NAME} {cc}\n", document_date=iso_(cc_date), _facts=[cc]))
    return {"id": pid, "title": title, "client": client, "start_date": start, "end_date": end, "documents": docs, **k}


class Judge:
    enabled, judge_model, unguarded = True, "made-up", "test of the rules alone"
    def __init__(self, pms, attributes, per_project, kind="completed", window=None, options=None, paper_state="asked", classify="similar_experience"):
        self.__dict__.update(locals()); self.calls = []
    def json_call(self, purpose, system, user, **k):
        self.calls.append(purpose)
        if purpose == "classify": return {"check_type": self.classify}
        if purpose == "shortlist": return {"projects": [{"id": p["id"], "why": "fits"} for p in self.pms.projects_]}
        if purpose == "pick": return {"2": list(range(1, 60))}
        if purpose == "window": return self.window or {"limit": False}
        if purpose == "split_alternatives": return self.options or {"phrase": None, "options": []}
        if purpose == "condition_kind": return {"kind": self.kind if self.kind != "orders" else "build", "words": user[11:], "order_is_enough": self.kind == "orders", "order_words": user[11:] if self.kind == "orders" else None}
        if purpose == "extract":
            f = re.search(r"Document: (.+?) \(", user).group(1)
            d = next(d for d in self.pms.all.values() if d["file_name"] == f)
            return {"relevant": True, "facts": [{"fact": q, "quote": q, "page": 1, "aspect": "work"} for q in d.get("_facts") or []]}
        if purpose == "judge":
            by = {}
            for i, t in re.findall(r"\[([^\]\s]+/E\d+)\] project: (.+?) \|", user): by.setdefault(t, []).append(i)
            out = []
            for t, ids in by.items():
                a = self.per_project.get(t) or self.per_project.get("*") or {}
                n = [x["n"] for x in self.attributes]; shows = a.get("shows", n)
                out.append({"project": t, "evidence_ids": ids, "work_type": a.get("work_type", "same"), "client_type": a.get("client_type", "govt"), "shows": shows,
                            "missing": [x for x in n if x not in shows], "options_shown": a.get("options_shown", {}), "reason": a.get("reason", "the client's paper says so")})
            return {"attributes": self.attributes, "projects": out, "summary": ""}
        if purpose == "client_papers":
            out = []
            for n, body in re.findall(r"(?s)(\d+)\. CONTRACT:(.+?)(?=\n\n\d+\. CONTRACT:|$)", user):
                m = re.search(r"This is to certify that (.+?)(?:\"|$)", body, re.S)
                out.append({"n": int(n), "state": self.paper_state, "words": m.group(1).strip()[:300] if m else ""})
            return {"projects": out}
        if purpose == "service_start": return {"begins": "not_said", "words": ""}
        return None
    def close(self): pass
    def metrics(self): return {}


def A(*texts):  # a text, or (text, core)
    return [{"n": i, "text": t if isinstance(t, str) else t[0], "core": True if isinstance(t, str) else t[1], "options": []} for i, t in enumerate(texts, 1)]

def run_exp(req, projects, attributes, per_project=None, evidence="Work order and completion certificate", category="experience_similar_works", bid=BID, tender=None, crit=None, **k):
    pms = PMS(projects=projects); j = Judge(pms, attributes, per_project or {}, **k)
    return judge_row(row(req, category, "Similar experience", evidence, **(crit or {})), pms, j, bid, tender)


P1 = project("p1", "ERP for Water Department", "Water Supply Department, Government of Madhya Pradesh",
   "Supply and implementation of ERP software for the department. Total order value Rs. 2,10,00,000", "has successfully implemented and completed the ERP software for our department")
P2 = project("p2", "ERP for Transport Board", "State Transport Board, Government of Gujarat",
   "Supply and implementation of ERP software for the board. Total order value Rs. 1,20,00,000", "has successfully implemented and completed the ERP software for our board", wo_date="05/05/2022", cc_date="11/02/2024", start="2022-05-05", end="2024-02-11")
