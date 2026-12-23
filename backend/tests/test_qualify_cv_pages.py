"""A staff CV annexed to a contract is no client's word about a project."""
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import _keep_facts, cv_page

CV = ("DATA BASE ANALYST 10\nA. B. EXAMPLE\n* Mobile No.: 90000 00000 * Email: a@example.in\nCARRIER OBJECTIVE\nSeeking growth.\nWORK EXPERIENCE\nExample Ltd (2010 - till date)\n"
      "TECHNICAL SKILLS: C#, SQL\nPreviously working on the University Academic Information System\nRole: Designing and testing")
SCOPE = ("Scope: payroll, employee transfer and promotion, contract management.\nRole: the Vendor shall supply the software. Date of birth of each employee is a field of the "
         "master. The system keeps the skill set of staff.")


def test_only_cv_pages_are_recognised():
    assert cv_page(CV) and not cv_page(SCOPE) and not cv_page("This is to certify that the vendor has the technical skills: satisfied")


def test_a_quote_from_a_cv_page_is_left_out_with_the_reason():
    bag = EvidenceBag("X")
    meta = {"_id": "d", "file_name": "c.pdf", "document_type": "Contract"}
    got = {"facts": [{"quote": "Previously working on the University Academic Information System", "page": 2, "fact": "f"},
                     {"quote": "the Vendor shall supply the software", "page": 1, "fact": "g"}]}
    ids = _keep_facts((meta, {1: SCOPE, 2: CV}, got), {"id": "p"}, bag)
    assert len(ids) == 1 and [e["page"] for e in bag.items] == [1] and "staff CV" in bag.rejected[-1]["reason"]
