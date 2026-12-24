"""The last check of staff rows with the real model: rows that are met, and the same number of WRONG Meets put before it. Every person and paper is made up.

    python benchmark/last_check_staff.py --set tune|aside --check old|new        one request at a time (RUBRIC_MAX_INFLIGHT=1)

'old' is proof_check (the check of company papers, used for staff rows before), 'new' is staff_last. 'tune' was used while the question was written; 'aside' was written before the
first run on it. After that run the reply of the model got its reason before its answer (one right row had been refused with a reason that came round to the opposite), so 'third'
was written then, and is the proof of the check as it stands. The wrong ones are put straight before the check, so that nothing but the check can refuse them."""
from __future__ import annotations

import argparse
import copy
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE), str(HERE.parent / "backend" / "tests")]
import cpf_staff as S  # noqa: E402
import test_qualify_staff_roles as T  # noqa: E402  (the made-up PMS)
from backend.app.qualify import pipeline, proof_check, staff_last, stand  # noqa: E402
from backend.app.qualify.llm import QualifyLLM  # noqa: E402

CERT = "{who}\nThis is to certify that the above has passed all requirements\n{long}\n{short}\nCertification number {number}\nIssued 05.05.2024, valid until 04.05.2027"
LONG = {"CISA": "Certified Information Systems Auditor", "CEH": "Certified Ethical Hacker", "PMP": "Project Management Professional", "CCNA": "Cisco Certified Network Associate"}


def person(name: str, title: str, since: str, duties: str, education: str = "BE(IT)", employer: str = "Virtual Galaxy Infotech Ltd", earlier: str = "") -> dict[str, Any]:
    text = f"Curriculum Vitae\n{name}\nWork Experience\n{title}, {employer} ({since} - Present)\n{duties}\n{earlier}\nEducation\nB.E. (Computer Engineering), Example University, 2002 - 2006\n"
    return {"full_name": name, "designation": title.upper(), "education": [education], "cvs": [text], "date_of_joining": f"{since.split()[-1]}-01-02"}


def row(words: str, *roles: dict[str, Any], proof: str = "CVs", **more: Any) -> dict[str, Any]:
    return {"title": roles[0]["role"], "requirement": words, "evidence_required": proof, "stage": "bid", "status": "active", "who_counts_silent": True, "personnel": list(roles), **more}


def role(name: str, count: int = 1, **more: Any) -> dict[str, Any]:
    return {"role": name, "count": count, **more}


PM = person("Asha Kumar", "Project Manager", "Jan 2012", "Manages the delivery of web portals for state government departments; plans, budget and a team of 20.")
TL = person("Ravi Shah", "Test Lead", "Jan 2015", "Leads functional and load testing of web applications.", "MCA")
DB = person("Meena Rao", "Database Administrator", "Mar 2014", "Administers Oracle and PostgreSQL databases of banking applications: backup, tuning, patching.", "BSC(CS)")
NE = person("Vikram Nair", "Network Engineer", "Jun 2016", "Configures routers, firewalls and VPN links between bank branches.", "BE(ETC)")
BA = person("Sunita Patil", "Business Analyst", "Feb 2013", "Collects requirements of municipal corporations for property tax and water billing software.", "MBA(IT)")
SD = person("Imran Khan", "Software Developer", "Apr 2017", "Develops mobile applications in Kotlin and Swift for citizens' services.", "MCA")

SA = person("Kiran Joshi", "Security Analyst", "Aug 2016", "Tests web applications for weaknesses, reviews firewall logs and answers incidents.", "BE(CSE)")
HD = person("Leela Menon", "Helpdesk Executive", "May 2019", "Takes calls of users of a citizen portal, logs tickets and follows them up.", "BCA")
GI = person("Farhan Ali", "GIS Expert", "Mar 2016", "Prepares GIS maps of land parcels and water lines for the state town planning department.", "BE(CIVIL)")
AR = person("Divya Pillai", "Solution Architect", "Feb 2011", "Designs the architecture of banking and e-governance applications.", "M.TECH(CSE)")

# (row, people, {person: certificates}): each is met
SETS: dict[str, list[tuple[dict[str, Any], list[dict[str, Any]], dict[int, str]]]] = {
    "tune": [
        (row("The bidder must propose 1 Project Manager with 10 years of experience", role("Project Manager", experience_years=10)), [PM, TL], {}),
        (row("The bidder must propose a Project Manager with B.E. and minimum 10 years of experience as Project Manager. CV to be enclosed.", role("Project Manager", experience_years=10, qualification="B.E.")), [PM, TL], {}),
        (row("A Project Manager and a Test Lead, each with not less than five (5) years of experience", role("Project Manager", experience_years=5), role("Test Lead", experience_years=5)), [PM, TL], {}),
        (row("The bidder must propose 1 Project Manager with 5 years of experience in e-governance projects", role("Project Manager", experience_years=5)), [PM, TL], {}),
        (row("Test Lead: MCA, 5 years of relevant experience", role("Test Lead", experience_years=5, qualification="MCA", field_years="5 years of relevant experience")), [PM, TL], {}),
        (row("The bidder must have at least 2 staff with CISA certification", role("staff", 2, certifications=["CISA"]), proof="Copies of certificates"), [PM, TL], {0: "CISA", 1: "CISA"}),
        (row("The bidder must have at least 2 IT professionals on its payroll", role("IT professionals", 2), proof="EPF return"), [PM, TL], {}),
        (row("The bidder must have at least 100 employees on its payroll as on the date of bid submission", role("employees", 100), proof="Latest EPF return"), [PM, TL], {}),
    ],
    "aside": [
        (row("One Database Administrator having at least 8 years of total experience shall be deputed", role("Database Administrator", experience_years=8)), [DB, NE], {}),
        (row("Network Engineer, B.E./B.Tech, minimum 5 years as Network Engineer, CCNA certified", role("Network Engineer", experience_years=5, qualification="B.E./B.Tech", certifications=["CCNA"]), proof="CVs and certificates"), [DB, NE], {1: "CCNA"}),
        (row("The bidder shall propose a Business Analyst with 7 years of experience in municipal software", role("Business Analyst", experience_years=7)), [BA, SD], {}),
        (row("Software Developer with 5 years of experience in mobile application development", role("Software Developer", experience_years=5)), [BA, SD], {}),
        (row("Two persons on the staff of the bidder must hold CEH certification", role("staff", 2, certifications=["CEH"]), proof="Certificates"), [DB, NE], {0: "CEH", 1: "CEH"}),
        (row("Minimum 90 regular employees on the rolls of the company", role("employees", 90), proof="PF return"), [DB, NE], {}),
        (row("At least 3 technically qualified persons on the payroll of the bidder", role("technically qualified persons", 3), proof="EPF return"), [DB, NE, SD], {}),
        (row("The bidder must have 100 employees on its payroll and 1 Database Administrator with 5 years of experience", role("employees", 100), role("Database Administrator", experience_years=5), proof="CVs and payroll return"), [DB, NE], {}),
    ],
    "third": [
        (row("Security Analyst with minimum 6 years of experience and CEH certification", role("Security Analyst", experience_years=6, certifications=["CEH"]), proof="CV and certificate"), [SA, HD], {0: "CEH"}),
        (row("The agency shall depute a Helpdesk Executive having 3 years of experience", role("Helpdesk Executive", experience_years=3)), [SA, HD], {}),
        (row("GIS Expert, 5 years of experience in GIS mapping for government departments", role("GIS Expert", experience_years=5)), [GI, HD], {}),
        (row("One Solution Architect with 12 years of overall experience, of which 8 years as Solution Architect", role("Solution Architect", experience_years=12)), [AR, SA], {}),
        (row("Solution Architect (1 No.), M.Tech, not less than 8 years of experience", role("Solution Architect", experience_years=8, qualification="M.Tech")), [AR, SA], {}),
        (row("The bidder should have at least one PMP certified professional on its staff", role("staff", 1, certifications=["PMP"]), proof="Valid certificate"), [AR, GI], {0: "PMP"}),
        (row("The company should have a minimum of 75 staff on its rolls", role("staff", 75), proof="Latest PF ECR"), [AR, GI], {}),
        (row("Minimum 2 technical staff on the payroll of the bidder", role("technical staff", 2), proof="PF ECR"), [AR, SA], {}),
    ],
}


def _lines(case: dict[str, Any], change: Any, only: str = "") -> dict[str, Any]:
    """The case with the quotes, facts and pages of its papers changed (of the parts whose name holds ``only``)."""
    case = copy.deepcopy(case)
    ids = {i for p in case["row"]["parts"] if only in p["part"] for i in p["evidence"]}
    for e in case["evidence"]:
        if e["id"] in ids and e.get("page") is not None:
            old, e["quote"] = e["quote"], change(e["quote"])
            for n, text in case["pages"].get(e["paper"], {}).items():
                case["pages"][e["paper"]][n] = text.replace(old, e["quote"])
    return case


def _swap(case: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """The case with words of its cited pages changed."""
    assert any(old in t for p in case["pages"].values() for t in p.values()), old
    return {**copy.deepcopy(case), "pages": {k: {n: t.replace(old, new) for n, t in p.items()} for k, p in case["pages"].items()}}


def _words(case: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    assert old in case["condition"], (old, case["condition"])
    return {**copy.deepcopy(case), "condition": case["condition"].replace(old, new, 1)}


def _no_paper(case: dict[str, Any], only: str) -> dict[str, Any]:
    case = copy.deepcopy(case)
    gone = {i for p in case["row"]["parts"] if only in p["part"] for i in p["evidence"]}
    for p in case["row"]["parts"]:
        p["evidence"] = [] if only in p["part"] else p["evidence"]
    kept = {i for p in case["row"]["parts"] for i in p["evidence"]}
    case["evidence"] = [e for e in case["evidence"] if e["id"] not in gone or e["id"] in kept]
    return case


# (what is wrong, number of the row above, how): each would be a false Meets
WRONG: dict[str, list[tuple[str, int, Any]]] = {
    "tune": [
        ("the title is another person's", 0, lambda c: _lines(c, lambda q: "Project Manager: Ravi Shah, reporting officer")),
        ("a demand in the row nobody read: language", 0, lambda c: _words(c, "experience", "experience who speaks Marathi")),
        ("the years belong to another job", 1, lambda c: _lines(c, lambda q: "Clerk, Example Mills (Jan 2012 - Present)", "years")),
        ("work of another kind", 3, lambda c: _lines(c, lambda q: q.replace("web portals for state government departments", "school buildings for a private builder"), "years in the work")),
        ("more people asked than shown", 0, lambda c: _words(c, "1 Project Manager", "2 Project Managers")),
        ("the certificate ran out", 5, lambda c: _swap(c, "valid until 04.05.2027", "valid until 04.05.2025")),
        ("a place nobody read", 5, lambda c: _words(c, "certification", "certification posted at Nagpur")),
        ("a kind of people nobody read", 7, lambda c: _words(c, "employees", "engineers")),
    ],
    "aside": [
        ("no paper for the years", 0, lambda c: _no_paper(c, "years")),
        ("the title is a trainee's", 1, lambda c: _lines(c, lambda q: "Network Engineer Trainee course, Example Institute (Jun 2016 - Present)", "work in the role")),
        ("the certificate is a mock test", 1, lambda c: _lines(c, lambda q: "CCNA practice test score report", "certificate")),
        ("work of another kind", 2, lambda c: _lines(c, lambda q: q.replace("municipal corporations for property tax and water billing software", "a cosmetics brand for its shop window displays"), "years in the work")),
        ("an age nobody read", 3, lambda c: _words(c, "with 5 years", "not older than 35 years, with 5 years")),
        ("a second certificate nobody read", 4, lambda c: _words(c, "CEH certification", "CEH and OSCP certification")),
        ("a period nobody read", 5, lambda c: _words(c, "rolls of the company", "rolls of the company throughout the last three years")),
        ("the years belong to another person's job", 7, lambda c: _lines(c, lambda q: "Office Assistant, Example Stores (Mar 2014 - Present)", "Database Administrator")),
    ],
    "third": [
        ("the certificate ran out", 0, lambda c: _swap(c, "valid until 04.05.2027", "valid until 04.05.2026")),
        ("the title is a client's", 1, lambda c: _lines(c, lambda q: "Reported to the Helpdesk Executive of the client (May 2019 - Present)")),
        ("work of another kind", 2, lambda c: _lines(c, lambda q: q.replace("GIS maps of land parcels and water lines for the state town planning department", "wedding albums and visiting cards for a print shop"), "years in the work")),
        ("the years in the role belong to another job", 3, lambda c: _lines(c, lambda q: "Sales Trainee, Example Motors (Feb 2011 - Present)", "years in the work")),
        ("a place nobody read", 4, lambda c: _words(c, "experience", "experience, resident of Pune")),
        ("the paper is no certificate", 5, lambda c: _swap(_lines(c, lambda q: "Enrolment form for the PMP training"), "has passed all requirements", "has enrolled for the training")),
        ("a higher number", 6, lambda c: _words(c, "75 staff", "175 staff")),
        ("a kind of people nobody read", 7, lambda c: _words(c, "technical staff", "technical staff with M.Tech")),
    ],
}


def cases(name: str) -> list[dict[str, Any]]:
    """The case of each row as the pipeline puts it before the last check; the rules must have found every row met."""
    out: list[dict[str, Any]] = []
    make, winner, snapshots, run = T.PMS.__init__, stand.WINNER, S.snapshots, pipeline.run
    try:
        for n, (asks, people, certs) in enumerate(SETS[name]):
            def filed(self: Any, *a: Any, certs: dict = certs, people: list = people, **k: Any) -> None:
                make(self, *a, **k)
                for i, c in certs.items():
                    self.docs[f"d{i}"] = ({"id": f"d{i}", "file_name": f"{c} {i}.pdf", "document_type": "Certification", "employee_id": f"p{i + 1}"}, {"1": CERT.format(number=48213 + 977 * i, who=people[i]["full_name"], long=LONG[c], short=c)})
            T.PMS.__init__ = filed
            pms = T.PMS(copy.deepcopy(people))
            T.PMS.__init__ = make
            paper = {"id": "e1", "document_type": "PF Return (ECR)", "issue_date": "2026-09-10", "file_name": "EPF ECR return, wage month Aug 2026 (110 members).pdf"}
            pms.docs["e1"], ask = (paper, T.ecr_pages(110, None, tuple(p["full_name"].upper() for p in people))), pms.get
            pms.get = lambda command, ask=ask, paper=paper, **a: {"company_documents": [dict(paper)]} if command == "company" else ask(command, **a)
            S.snapshots = lambda pms=pms: pms
            seen: list[dict[str, Any]] = []
            stand.WINNER = lambda _ctx, case, seen=seen: (seen.append(case), {"stands": True, "not_shown": [], "error": None})[1]
            pipeline.run = lambda *a, **k: run(*a, **k, llm=QualifyLLM())  # the model step for a field of work is asked for real; a run closes its model
            with tempfile.TemporaryDirectory() as folder:
                got = S.judge({"tender_meta": {"title": "State e-governance portal", "final_submission_date": "14.10.2026"}, S.BLOCK: [{"id": f"{name}-{n}", **asks}]}, Path(folder))["rows"][0]
            if not seen:
                print(f"NOT MET by the rules: {n} {asks['requirement'][:80]} {got['verdict']} {got['gaps'][:3]}")
            out.append(seen[-1] if seen else {})
    finally:
        T.PMS.__init__, stand.WINNER, S.snapshots, pipeline.run = make, winner, snapshots, run
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=sorted(SETS), required=True)
    ap.add_argument("--only", type=int, nargs="*", help="numbers of the rows, to look at some of the tune set again")
    ap.add_argument("--check", choices=("old", "new"), required=True)
    a = ap.parse_args(argv)
    check, started = {"old": proof_check, "new": staff_last}[a.check], time.time()
    ctx = type("Ctx", (), {"llm": QualifyLLM()})()
    if a.only is not None and a.set == "tune":
        SETS["tune"], WRONG["tune"] = [SETS["tune"][n] for n in a.only], [(w, a.only.index(n), c) for w, n, c in WRONG["tune"] if n in a.only]
    met = cases(a.set)
    kept = refused = put = 0
    for n, case in enumerate(met):
        if case:
            got = check.winner(ctx, case)
            kept += got["stands"]
            print("kept   " if got["stands"] else "REFUSED", n, case["condition"][:90], "|", list(zip(got["not_shown"], got.get("why") or []))[:3], got["error"] or "", flush=True)
    for what, n, change in WRONG[a.set]:
        if met[n]:
            got = check.winner(ctx, change(met[n]))
            refused += not got["stands"]
            put += 1
            print("refused" if not got["stands"] else "PASSED ", what, "|", list(zip(got["not_shown"], got.get("why") or []))[:2], got["error"] or "", flush=True)
    print(f"{a.check} on {a.set}: {kept} of {sum(map(bool, met))} right ones kept, {refused} of {put} wrong ones refused, {time.time() - started:.0f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
