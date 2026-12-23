"""The day an audited statement is signed counts also when only the page shows it."""
from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.tests.test_qualify_pq_fixes import _pms

DOC = [{"id": "f", "document_type": "Financial Statement", "file_name": "Financial Statement 2023-2024.pdf"}]


@pytest.mark.parametrize("line, held", [("Satara, dated the 9th of April 2024", True), ("Satara, dated the 9th of October 2024", False), ("Satara", False)])
def test_the_signing_day_on_the_page(tmp_path, line, held):
    ctx = Ctx(_pms(tmp_path, DOC, {"f": {1: f"Balance Sheet as at 31st March 2024\nAuditor's report\n{line}"}}), QualifyLLM(enabled=False), date(2024, 9, 12), {})
    assert ("2023-24" in C.audited_by_bid(ctx)) is held
