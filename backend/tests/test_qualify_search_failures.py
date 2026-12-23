"""A search PMS does not answer is an unanswered question, never 'nothing found'."""
from datetime import date

import httpx
import pytest

from backend.app.qualify import services as SV
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import PMSError, ReadOnlyPMS

from backend.tests.test_qualify_services import BOTH, HOST, LETTER, OWN, PMS


class Failing(PMS):
    def __init__(self, *papers, bad="OEM"):
        super().__init__(*papers)
        self.bad = bad

    def get(self, command, **a):
        if command == "search" and self.bad in str(a.get("q")):
            raise PMSError("PMS search did not answer (ReadTimeout)")
        return super().get(command, **a)


def ctx(pms):
    c = Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 3, 11), {})
    c.identity["legal_name"] = "LAKESIDE SYSTEMS LIMITED"
    return c


def test_a_lost_warning_is_never_silent():
    c, crit = ctx(Failing(LETTER)), {"id": "A", "requirement": OWN}
    with pytest.raises(PMSError):
        SV.other_provider_parts(c, crit, EvidenceBag("A"))
    assert c.named_providers is None  # asked again for the next row
    p = SV.provider_not_searched(crit, PMSError("x"))
    assert p[0]["blocks"] and "WARNING" in p[0]["needs_review"][0]
    assert SV.provider_not_searched({"requirement": "The bidder should have 50 staff."}, PMSError("x")) == []


def test_services_and_hosting_say_that_the_search_failed():
    c = ctx(Failing(bad="onsite"))
    parts, _ = SV.service_parts(c, "Support", SV.named_services(BOTH), EvidenceBag("A"))
    assert "did not answer" in parts[0]["explanation"] and "did not answer" not in parts[1]["explanation"]
    assert "did not answer" in SV.graded_hosting_parts(ctx(Failing(bad="Tier")), {"id": "A", "requirement": HOST}, EvidenceBag("A"))[0]["explanation"]


@pytest.mark.parametrize("failures, answered", [(1, True), (5, False)])
def test_a_timeout_is_tried_again_once_and_then_said(tmp_path, monkeypatch, failures, answered):
    monkeypatch.setenv("PMS_URL", "https://pms.example")
    monkeypatch.setenv("PMS_TOKEN", "t")
    left = [failures]

    def answer(request):
        left[0] -= 1
        if left[0] >= 0:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"results": []})
    pms = ReadOnlyPMS(tmp_path, transport=httpx.MockTransport(answer), min_interval=0, sleep=lambda s: None)
    if answered:
        assert pms.get("search", q="x") == {"results": []}
    else:
        with pytest.raises(PMSError, match="did not answer"):
            pms.get("search", q="x")
        assert not list(tmp_path.glob("search__*"))  # a failure is not remembered as an answer
