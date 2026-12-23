"""A Meets whose projects were all dropped or lowered after the verdict was worked out does not stay a Meets."""
import pytest

from backend.app.qualify.policy import MEETS, PARTIAL, UTV, enforce_part


def _part(*projects):
    ev = [{"id": f"E{n}", "quote_verified": ok, "file_name": f"{n}.pdf", "extracted_by": "llm", **more} for n, (_, ok, more) in enumerate(projects)]
    ev.append({"id": "EX", "quote_verified": True, "file_name": "other.pdf", "extracted_by": "llm"})  # cited beside the projects
    return enforce_part({"part": "x", "check_type": "similar_experience", "verdict": MEETS, "explanation": "done", "evidence_ids": [e["id"] for e in ev],
                         "assessments": [{"status": s, "evidence_ids": [f"E{n}"]} for n, (s, _, _) in enumerate(projects)]}, ev)


DOUBT = {"pms_note": {"level": "template", "kind": "not signed", "quote": "UNSIGNED"}}


@pytest.mark.parametrize("projects, verdict", [
    ([("match", True, {})], MEETS), ([("related", True, {})], UTV), ([("related", True, {}), ("close", True, {})], PARTIAL),
    ([("match", False, {})], UTV), ([("match", True, DOUBT)], UTV), ([("match", True, DOUBT), ("match", True, {})], MEETS)])
def test_meets_needs_a_project_that_still_counts(projects, verdict):
    got = _part(*projects)
    assert got["verdict"] == verdict
    assert (verdict == MEETS) == (not any("no project that fully counts" in x for x in got["needs_review"]))
