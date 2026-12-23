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


def test_the_signature_remark_changes_no_verdict():
    bag = EvidenceBag("X")
    bag.items += [{"id": "X/E1", "file_name": "a.pdf", "document_type": "Agreement"},
                  {"id": "X/E2", "file_name": "b.pdf", "document_type": "Contract", "signed_by_both": True},
                  {"id": "X/E3", "file_name": "c.pdf", "document_type": "Completion Certificate"}]
    part = {"verdict": "Meets", "evidence_ids": ["X/E1", "X/E2", "X/E3"]}
    scan_notes([part], bag)
    assert part["verdict"] == "Meets" and part["needs_review"] == ["signature by the client not confirmed: a.pdf"]
