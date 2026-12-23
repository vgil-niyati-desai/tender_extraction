"""What a person wrote in PMS about a paper: a warning in the row, and a reason not to take that paper alone as proof."""
import pytest

from backend.app.qualify.policy import MEETS, PARTIAL, enforce_part
from backend.app.qualify.template import flagged, read_note


@pytest.mark.parametrize("note, level, kind", [
    ("Service agreement for hosting. UNSIGNED, UNDATED: date line blank, witness names blank.", "template", "not signed"),
    ("Typed agreement (12 pages); no signatures or stamp paper; cites the order.", "template", "not signed"),
    ("Signed on the vendor's side only (the bank's block is blank).", "template", "not signed"),
    ("Date blank; signature blocks and witness fields blank: final copy.", "template", "not signed"),
    ("WEAK EVIDENCE: placeholder in the text; ask the client for a clean copy.", "template", "weak evidence"),
    ("Counterparty to the client is Local Partner Ltd, not the company directly.", "template", "made with another company"),
    ("This record covers: agreement undated.", "warning", "undated"),
    ("As read: Price left blank on page.", "warning", "price not readable"),
    ("States migration and training complete, go-live pending.", "warning", "something pending"),
])
def test_a_note_that_doubts_the_paper(note, level, kind):
    got = read_note(note)
    assert got and (got["level"], got["kind"]) == (level, kind) and got["quote"]


@pytest.mark.parametrize("note", [
    None, "", "Signed on both sides on 9 October 2023.", "Signed by the Managing Director.",
    "Another unsigned draft exists as a separate record.", "The earlier 'undated' wording is superseded.",
    "Not attached to a project, pending management confirmation.", "Figures entered as DRAFT company financial records."])
def test_harmless_notes(note):
    assert read_note(note) is None


def _ev(i, **more):
    return {"id": i, "pms_doc_id": i, "file_name": f"{i}.pdf", "quote_verified": True, "extracted_by": "llm", **more}


def test_a_doubted_paper_alone_is_not_meets_and_another_paper_carries_the_verdict():
    doubted = _ev("A", pms_note={"level": "template", "kind": "not signed", "quote": "UNSIGNED"})
    assert flagged(doubted) and not flagged(_ev("B")) and not flagged(_ev("C", pms_note={"level": "warning"}))
    part = {"part": "x", "check_type": "experience", "verdict": MEETS, "explanation": "ok", "evidence_ids": ["A"]}
    alone = enforce_part(dict(part), [doubted])
    assert alone["verdict"] == PARTIAL and "UNSIGNED" in " ".join(alone["needs_review"])
    both = enforce_part({**part, "evidence_ids": ["A", "B"]}, [doubted, _ev("B")])
    assert both["verdict"] == MEETS and both["evidence_ids"] == ["B"] and "UNSIGNED" in " ".join(both["policy_notes"])
