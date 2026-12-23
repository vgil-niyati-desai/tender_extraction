"""One paper filed twice is one paper: it never makes two projects of one."""
from backend.app.qualify import same_paper as S
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import _filed_twice, distinct_projects
from backend.app.qualify.pipeline import scan_notes

WORDS = "certify that the vendor designed developed delivered livestock registration platform covering animal tagging breeding records " \
        "veterinary dispensaries vaccination reporting dashboards mobile application training support satisfactory performance authority " \
        "signed commissioner department husbandry dairy state government office phone reference letter dated project implementation".split()
LETTER = " ".join(WORDS) + " Ref 4521/2025 dated 18-11-2025 phone 022-27641234"
PLAIN = " ".join(WORDS)


def test_the_same_letter_scanned_twice_and_a_look_alike():
    scan = LETTER.replace("vaccination", "vaccinat1on")
    other = LETTER.replace("4521/2025", "7788/2024").replace("18-11-2025", "02-03-2024")
    p = {"a": S.fingerprint({1: LETTER}), "b": S.fingerprint({4: scan, 5: "an order of another kind " * 9}), "c": S.fingerprint({1: other}),
         "d": S.fingerprint({1: PLAIN})}
    assert S.groups(p) == {"a": "a", "b": "a"}  # same words with other numbers, or without any, are not the same paper


def test_twin_contracts_with_one_page_in_common_are_two_papers():
    first = {1: PLAIN + " order 1111/2024 dated 01-02-2024 value 4500000", 2: LETTER}
    second = {1: PLAIN + " order 9999/2023 dated 07-08-2023 value 8800000", 2: LETTER}
    assert not S.same(S.fingerprint(first), S.fingerprint(second))
    assert S.same(S.fingerprint(first), S.fingerprint({3: first[1], 4: first[2], 5: "annexure " * 40}))


def _bag(**more):
    bag = EvidenceBag("X")
    for n, (pid, client) in enumerate((("P1", "Breeding Authority"), ("P2", "Dairy Department")), 1):
        bag.items.append({"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"{pid}.pdf", "client": client, "document_type": "Client Testimonial",
                          "extracted_by": "llm", **more})
    return bag, [{"project": "Livestock platform", "project_id": "P1", "evidence_ids": ["X/E1"]},
                 {"project": "System integrator selection", "project_id": "P2", "evidence_ids": ["X/E2"]}]


def test_two_projects_resting_on_one_paper_count_once_and_the_row_says_so():
    bag, two = _bag()
    by_id = {e["id"]: e for e in bag.items}
    assert len(distinct_projects(two, by_id)) == 2 and not _filed_twice(distinct_projects(two, by_id), by_id)
    bag, two = _bag(same_paper="d1")
    by_id = {e["id"]: e for e in bag.items}
    got = distinct_projects(two, by_id)
    assert len(got) == 1 and "P1.pdf and P2.pdf" in _filed_twice(got, by_id)[0]


def _contract_part(*projects, verdict="Meets", required=None):
    bag = EvidenceBag("X")
    part = {"verdict": verdict, "evidence_ids": [], "assessments": [], "project_count": {"required": required}}
    for n, papers in enumerate(projects):
        ids = []
        for kind, more in papers:
            bag.items.append({"id": f"X/E{len(bag.items)}", "file_name": f"{n}-{kind}.pdf", "document_type": kind, **more})
            ids.append(bag.items[-1]["id"])
        part["assessments"].append({"status": "match", "project_id": f"P{n}", "evidence_ids": ids})
        part["evidence_ids"] += ids
    scan_notes([part], bag)
    return part["verdict"], [x for x in part.get("needs_review") or [] if "signature" in x]


def test_the_signature_remark_only_where_a_contract_stands_alone_and_decides():
    contract, order = ("Contract", {}), ("Work Order", {})
    verdict, said = _contract_part([contract])
    assert verdict == "Meets" and len(said) == 1 and "0-Contract.pdf" in said[0]
    assert not _contract_part([contract, order])[1]  # its own order supports it
    assert not _contract_part([contract], [order])[1]  # another project carries the row
    assert _contract_part([contract], [order], required=2)[1]  # both are needed
    assert not _contract_part([("Contract", {"signed_by_both": True})])[1]
    assert not _contract_part([contract], verdict="Unable to Verify")[1]


def _order(ref, date, amount, firm="Alpha Foods", stamp="", noise=lambda t: t):
    text = (f"{firm} Pvt Ltd purchase order number {ref} dated {date} for supply installation configuration training and maintenance of the "
            "enterprise resource planning software at the soya processing unit including stores purchase production quality despatch accounts "
            f"payroll modules total amount rupees {amount} only payable in four instalments GSTIN 27AAACV5098G1Z1 telephone 0712-2234567 "
            f"mobile 9822012345 pin 440010 authorised signatory seal of the company {stamp}")
    return S.fingerprint({1: noise(text)})


def test_two_orders_from_one_template_are_two_papers():
    one = _order("1W24Y-00147", "01-03-2025", "4,50,000")
    assert not S.same(one, _order("SGPPL/024-25/0070", "20-02-2025", "6,75,000", firm="Beta Proteins"))
    assert not S.same(one, _order("1W24Y-00147", "15-11-2023", "4,50,000"))  # only the date
    assert not S.same(one, _order("1W24Y-00147", "01-03-2025", "8,12,500"))  # only the amount


def test_another_scan_of_one_order_stays_one_paper():
    one = _order("1W24Y-00147", "01-03-2025", "4,50,000", stamp="page 547")
    assert S.same(one, _order("1W24Y-00147", "01-03-2025", "4,50,000", stamp="page 397"))  # the bid's own page stamp
    assert S.same(one, _order("1W24Y-00147", "01-03-2025", "4,60,000", stamp="page 547"))  # one digit: misread, not another order
    assert S.same(one, _order("1W24Y-00147", "01-03-2025", "4,50,000", firm="Alpha F00ds", noise=lambda t: t.replace("payroll", "payrol1")))


def test_the_records_of_two_orders_tell_them_apart_only_when_reference_and_date_both_differ():
    a, b = ("1W24Y-00147", "2025-03-01"), ("SGPPL/024-25/0070", "2025-02-20")
    assert S.records_differ(a, b) and not S.records_differ(a, ("1W24Y-00147", "2025-02-20")) and not S.records_differ(a, ("X/1", "2025-03-01"))
    assert not S.records_differ(a, ("", "2025-02-20")) and not S.records_differ(None, b)
    page = _order("1W24Y-00147", "01-03-2025", "4,50,000")
    assert S.groups({"a": page, "b": page}) and not S.groups({"a": page, "b": page}, {"a": a, "b": b})
