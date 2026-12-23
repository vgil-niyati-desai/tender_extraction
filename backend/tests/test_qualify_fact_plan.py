"""fact_plan.py: what a requirement asks, verified in code, and the guards on the verdict. All wordings are invented."""
import pytest

from backend.app.qualify import fact_plan as F
from backend.app.qualify.context import part
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV, combine


def fact(words, kind="none", nature="prove", holder="bidder", numbers=(), group=0, **kw):
    return {"words": words, "kind": kind, "nature": nature, "holder": holder, "either_group": group,
            "numbers": [{"what": w, "value": v, "unit": u} for w, v, u in numbers],
            "period": "", "qualifiers": [], "proof": "", **kw}


def crit(req, **kw):
    return {"id": "X1", "title": "", "requirement": req, "evidence_required": "", **kw}


def settle(c, facts, rules=("other",)):
    return F.settle(c, {"facts": facts, "ok": True, "problems": [], "attempts": 1}, list(rules))


def verdict(parts):
    return combine([p for p in parts if not p.get("formality")])


def test_words_and_numbers_must_be_in_the_row():
    c = crit("The applicant shall employ at least 60 divers and own 2 barges.")
    ok = [fact("shall employ at least 60 divers", "headcount", numbers=[("people", 60, "none")]),
          fact("own 2 barges", numbers=[("count", 2, "none")])]
    assert not any(F.verify_plan(c, ok).values())
    bad = [fact("shall employ at least 60 trained divers", "headcount", numbers=[("people", 90, "none")]), ok[1]]
    got = F.verify_plan(c, bad)
    assert got["words"] and got["numbers"]


@pytest.mark.parametrize("text,value,unit", [("turnover of Rs 7.5 crore", 7.5, "crore"), ("turnover of Rs 7,50,00,000", 7.5, "crore"),
                                             ("turnover of seven lakh", 7, "lakh")])
def test_number_forms(text, value, unit):
    c = crit(f"The firm needs a {text}.")
    assert not F.verify_plan(c, [fact(text, "turnover", numbers=[("amount", value, unit)])])["numbers"]


def test_uncovered_condition_is_reported_but_headings_and_papers_are_not():
    c = crit("Marine strength. The applicant shall employ 60 divers stationed permanently at the Goa harbour base. "
             "Copy of the payroll must be enclosed with the bid papers.")
    got = F.verify_plan(c, [fact("shall employ 60 divers", "headcount")])
    assert len(got["uncovered"]) == 1 and "harbour" in got["uncovered"][0]
    lead = crit("The applicant must possess valid safety approvals as under: i. ISO 45001")
    assert not F.verify_plan(lead, [fact("ISO 45001", "certification")])["uncovered"]


class FakeLLM:
    enabled = True

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def json_call(self, purpose, system, user, **kw):
        self.asked.append(user)
        return self.replies.pop(0)


def test_one_retry_then_the_rules_stand():
    c = crit("The applicant shall employ 60 divers.")
    good, bad = {"facts": [fact("shall employ 60 divers", "headcount")]}, {"facts": [fact("shall employ 60 cooks", "headcount")]}
    llm = FakeLLM(bad, good)
    assert F.plan_row(llm, c)["ok"] and "not in the requirement" in llm.asked[1]
    failed = F.plan_row(FakeLLM(bad, bad), c)
    assert not failed["ok"] and F.settle(c, failed, ["personnel"]) is None
    assert not F.plan_row(FakeLLM(None, None), c)["ok"]


def test_place_of_staff_blocks_meets():
    c = crit("The applicant shall employ 60 divers at its Goa base.")
    s = settle(c, [fact("shall employ 60 divers", "headcount"), fact("at its Goa base")], ["personnel"])
    parts = F.apply(c, s, [part("Staff", "personnel", MEETS, "72 on the register", ["X1/E1"])])
    assert s["types"] == ["personnel"] and verdict(parts) == PARTIAL
    assert any(p.get("needs_review") for p in parts)


def test_each_member_blocks_meets_unless_the_partner_is_optional():
    facts = [fact("registered under the Companies Act", "legal_entity", holder="each_member")]
    ok = [part("Entity", "legal_entity", MEETS, "registered", ["X1/E1"])]
    strict = crit("Every partner must be registered under the Companies Act by itself.")
    assert verdict(F.apply(strict, settle(strict, facts), [dict(p) for p in ok])) == PARTIAL
    loose = crit("The applicant and its partner, if any, must be registered under the Companies Act.")
    assert verdict(F.apply(loose, settle(loose, facts), [dict(p) for p in ok])) == MEETS


@pytest.mark.parametrize("holder", ["oem", "cloud_provider", "subcontractor"])
def test_third_party_condition_is_never_does_not_meet(holder):
    c = crit("The hosting partner shall have a turnover of 900 crore.")
    s = settle(c, [fact("shall have a turnover of 900 crore", "turnover", holder=holder)], ["turnover"])
    parts = F.apply(c, s, [part("Turnover", "turnover", DNM, "below", ["X1/E1"], noncompliance=["X1/E1"])])
    assert verdict(parts) == UTV


def test_rule_only_row_is_a_declaration():
    c = crit("The applicant accepts the arbitration clause.")
    assert settle(c, [fact(c["requirement"], nature="declare")], ["legal_entity"])["types"] == ["declaration"]


def test_one_alternative_is_enough_and_none_shown_is_not():
    c = crit("The applicant shall be a company or hold a shop licence.")
    s = settle(c, [fact("be a company", "legal_entity", group=1), fact("hold a shop licence", "registration", group=1)])
    entity = lambda v: part("Entity", "legal_entity", v, "", ["X1/E1"])  # noqa: E731
    shop = lambda v: part("Shop", "tax_registration", v, "", ["X1/E2"])  # noqa: E731
    assert verdict(F.apply(c, s, [entity(MEETS), shop(UTV)])) == MEETS
    assert verdict(F.apply(c, s, [entity(UTV), shop(UTV)])) == UTV
    assert verdict(F.apply(c, s, [entity(DNM), shop(UTV)])) == UTV


def test_disagreement_with_the_rules_is_flagged():
    c = crit("The applicant shall have been in operation for 12 years.")
    s = settle(c, [fact("in operation for 12 years", "years_in_business")], ["similar_experience"])
    p = F.apply(c, s, [part("Years", "years_in_business", MEETS, "", ["X1/E1"])])
    assert "similar experience only in the rules" in p[0]["needs_review"][0] and verdict(p) == MEETS


def test_a_condition_on_the_projects_belongs_to_the_experience_check():
    c = crit("The applicant shall have built 3 bridges. Each project should have used 4 cranes. It must own a dry dock.")
    s = settle(c, [fact("built 3 bridges", "experience"), fact("Each project should have used 4 cranes"),
                   fact("must own a dry dock")])
    assert [b["words"] for b in s["blockers"]] == ["must own a dry dock"]


def test_facility_is_not_an_office():
    c = crit("The applicant shall run a warehouse located in Assam.")
    s = settle(c, [fact("run a warehouse located in Assam", "local_presence")], ["local_presence"])
    assert s["types"] == ["other"] and s["blockers"]


def test_years_in_business_uses_the_plan_number():
    c = crit("With accounts of 3 years and in operation for 12 years.")
    s = settle(c, [fact("in operation for 12 years", "years_in_business", numbers=[("years", 12, "none")])])
    assert F.check_row(c, s, "years_in_business")["numeric_rule"]["min_value"] == 12
    assert F.check_row(c, s, "turnover") is c


def test_undertaking_beside_a_fact_is_an_action_only():
    c = crit("The applicant shall hold ISO 45001 and accept the penalty clause.")
    s = settle(c, [fact("hold ISO 45001", "certification"), fact("accept the penalty clause", nature="declare")])
    parts = F.apply(c, s, [part("ISO 45001", "certification", MEETS, "", ["X1/E1"])])
    assert verdict(parts) == MEETS and any(p.get("actions") for p in parts)


# ---------------------------------------------------------------- the hook in the pipeline

class NoPMS:
    def get(self, *a, **k):
        return {}


def _evaluate(monkeypatch, c, plan, mode="replace", verdicts=None):
    from backend.app.qualify import pipeline as PL
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    ctx = Ctx(NoPMS(), QualifyLLM(enabled=False), None, {})
    if plan is not None:
        ctx.fact_plans[c["id"]] = plan
    ctx.plan_mode = mode
    ran = []

    def check(ctx, crit, bag, t):
        ran.append(t)
        ev = bag.add_record("staff", "register", fact="72 divers", supports="staff")
        if verdicts:
            v = verdicts[t]
            ids = [bag.add_quote({"_id": "d", "file_name": "d.pdf"}, {1: "a quoted line of proof"}, "a quoted line of proof",
                                 page=1, fact="a quoted line of proof", supports=t, extracted_by="pattern")]
            return [part(t, t, v, "", ids, noncompliance=ids if v == DNM else None)], None, [], {}
        return [part("Staff", "personnel", MEETS, "72 on the register", [ev])], None, [], {}
    monkeypatch.setattr(PL, "_run_check", check)
    return PL.evaluate(ctx, c), ran


def test_pipeline_plan_blocks_meets_and_is_recorded(monkeypatch):
    c = crit("The applicant shall employ at least 60 divers at its Goa base.", category="personnel")
    plan = {"facts": [fact("shall employ at least 60 divers", "headcount"), fact("at its Goa base")], "ok": True,
            "problems": [], "attempts": 1}
    out, ran = _evaluate(monkeypatch, c, plan)
    assert ran == ["personnel"] and out["verdict"] == PARTIAL and out["needs_review"]
    assert out["fact_plan"]["source"] == "plan" and out["classified_by"] == "plan"


def test_pipeline_without_a_plan_is_the_rules_and_a_failed_plan_is_flagged(monkeypatch):
    c = crit("The applicant shall employ at least 60 divers.", category="personnel")
    out, _ = _evaluate(monkeypatch, c, None)
    assert out["verdict"] == MEETS and out["fact_plan"] == {"source": "rules"} and not out["needs_review"]
    failed = {"facts": [], "ok": False, "problems": ["no reply from the planner"], "attempts": 2}
    out, ran = _evaluate(monkeypatch, c, failed)
    assert ran == ["personnel"] and out["verdict"] == MEETS and out["needs_review"]
    assert out["fact_plan"]["source"] == "rules"


# ---------------------------------------------------------------- mode 'add': the rules' plan plus the planner's

def _plan(*facts, ok=True):
    return {"facts": list(facts), "ok": ok, "problems": [] if ok else ["x"], "attempts": 1}


def test_add_runs_both_kinds_and_flags_the_row(monkeypatch):
    c = crit("The maker or its authorised dealer shall have a turnover of 30 crore.", category="turnover")
    p = _plan(fact("shall have a turnover of 30 crore", "turnover"), fact("its authorised dealer", "oem_authorisation"))
    out, ran = _evaluate(monkeypatch, c, p, "add", {"turnover": MEETS, "oem_authorisation": UTV, "personnel": UTV})
    assert set(ran) == {"turnover", "oem_authorisation"} and out["verdict"] == PARTIAL
    assert any("read this row differently" in r for r in out["review_reasons"])
    assert out["fact_plan"]["source"] == "rules+plan"


def test_add_keeps_the_rules_check_the_plan_does_not_name():
    c = crit("The applicant shall have been in operation for 12 years.")
    s = F.supplement(c, _plan(fact("in operation for 12 years", "years_in_business")), ["similar_experience"])
    assert s["types"] == ["similar_experience", "years_in_business"] and s["added"] == ["years_in_business"]
    got = F.add_to_rules(c, s, [part("Work", "similar_experience", UTV, ""), part("Years", "years_in_business", MEETS, "", ["X1/E1"])])
    assert verdict(got) == PARTIAL and "similar experience only in the rules" in got[0]["needs_review"][0]


def test_add_changes_nothing_when_both_agree(monkeypatch):
    c = crit("The applicant shall employ at least 60 divers.", category="personnel")
    p = _plan(fact("shall employ at least 60 divers", "headcount"))
    with_plan, ran = _evaluate(monkeypatch, c, p, "add")
    rules, _ = _evaluate(monkeypatch, c, None)
    assert ran == ["personnel"] and with_plan["verdict"] == rules["verdict"] == MEETS
    assert with_plan["parts"] == rules["parts"] and not with_plan["needs_review"]


@pytest.mark.parametrize("start,end", [(MEETS, PARTIAL), (PARTIAL, PARTIAL), (UTV, UTV), (DNM, DNM)])
def test_add_uncovered_fact_is_named_and_only_blocks_meets(start, end):
    c = crit("The applicant shall employ 60 divers at its Goa base.")
    s = F.supplement(c, _plan(fact("shall employ 60 divers", "headcount"), fact("at its Goa base")), ["personnel"])
    got = F.add_to_rules(c, s, [part("Staff", "personnel", start, "", ["X1/E1"])])
    assert verdict(got) == end and "Goa base" in got[-1]["gaps"][0]


def test_add_does_not_name_again_what_a_rule_already_shows():
    c = crit("The applicant shall hold GST registration and give a cancelled cheque.")
    s = F.supplement(c, _plan(fact("hold GST registration", "registration"), fact("a cancelled cheque")), ["tax_registration"])
    bank = {**part("Bank account proof (cancelled cheque)", "tax_registration", UTV, ""), "formality": True}
    got = F.add_to_rules(c, s, [part("GST", "tax_registration", MEETS, "", ["X1/E1"]), bank])
    assert len(got) == 2 and verdict(got) == MEETS


def test_add_never_refutes_from_the_bidders_papers_for_a_third_party():
    c = crit("The hosting partner shall have a turnover of 900 crore.")
    s = F.supplement(c, _plan(fact("shall have a turnover of 900 crore", "turnover", holder="cloud_provider")), ["other"])
    got = F.add_to_rules(c, s, [part("Turnover", "turnover", DNM, "below", ["X1/E1"], noncompliance=["X1/E1"])])
    assert s["types"] == ["turnover"] and verdict(got) == UTV


def test_add_failed_plan_leaves_the_rules():
    assert F.supplement(crit("Anything."), _plan(ok=False), ["turnover"]) is None


def test_the_switch_is_off_by_default():
    import inspect
    from backend.app.qualify.pipeline import run
    assert inspect.signature(run).parameters["plan_mode"].default == "off"


# ---------------------------------------------------------------- whose condition, and the maker's letter

@pytest.mark.parametrize("words,either", [
    ("The OEM or its authorised dealer shall run a paint shop", True),
    ("The bidder / OEM shall run a paint shop", True),
    ("The applicant or the cloud service provider shall run a paint shop", True),
    ("The Principal Bidder/OEM or Authorised partner shall run a paint shop", True),
    ("The OEM shall run a paint shop", False),
    ("The cloud service provider shall run a paint shop", False),
    ("The bidder shall attach the brochure of the OEM", False)])
def test_wording_that_allows_either_party_is_the_bidders(words, either):
    c = crit(words + ".")
    assert F.either_party(c["requirement"], words) is either
    s = settle(c, [fact(words, "experience", holder="oem")])
    assert bool(s["holder"]) is not either


def test_either_party_reads_the_facts_own_sentence_only():
    c = crit("The OEM or its authorised dealer shall run a paint shop. The OEM shall have sold 400 lathes.")
    assert not F.either_party(c["requirement"], "shall have sold 400 lathes")
    assert F.either_party(c["requirement"], "shall run a paint shop")


def _letter_row(req, evidence="", words="should have a yearly turnover of 30 crore", verdicts=(MEETS, UTV)):
    c = crit(req, evidence_required=evidence)
    s = F.supplement(c, _plan(fact(words, "turnover")), ["oem_authorisation"])
    got = F.add_to_rules(c, s, [part("Letter", "oem_authorisation", verdicts[1], ""),
                                part("Turnover", "turnover", verdicts[0], "", ["X1/E1"],
                                     noncompliance=["X1/E1"] if verdicts[0] == DNM else None)])
    return got


BASE = "OEM and/or authorised dealer should have a yearly turnover of 30 crore."


def test_letter_part_is_shown_but_not_counted_when_the_row_asks_for_no_letter():
    got = _letter_row(BASE)
    assert verdict(got) == MEETS and len(got) == 2 and any(p.get("needs_review") for p in got)
    assert verdict(_letter_row(BASE, verdicts=(UTV, UTV))) == UTV      # the turnover still needs its own proof
    assert verdict(_letter_row(BASE, verdicts=(DNM, UTV))) == DNM


@pytest.mark.parametrize("req,evidence", [
    (BASE, "MAF"), (BASE, "Authorisation letter"), (BASE, "certificate from the OEM"), (BASE, "OEM's partner certificate"),
    (BASE + " It should be duly certified by the OEM.", ""),
    (BASE + " Stock of spare parts nearby.", "")])   # a passage the plan leaves out
def test_letter_part_counts_when_a_paper_is_asked_or_a_word_is_left_out(req, evidence):
    assert verdict(_letter_row(req, evidence)) == PARTIAL


def test_one_certificate_does_not_stand_for_its_neighbours():
    c = crit("The applicant should hold ISO 22000 and PCI-DSS.")
    s = F.supplement(c, _plan(fact("ISO 22000", "certification"), fact("PCI-DSS", "certification")), ["other"])
    one = F.add_to_rules(c, s, [part("ISO 22000", "certification", MEETS, "", ["X1/E1"])])
    assert verdict(one) == PARTIAL and "PCI-DSS" in one[-1]["gaps"][0]
    both = F.add_to_rules(c, s, [part("ISO 22000", "certification", MEETS, "", ["X1/E1"]),
                                 part("PCI DSS certificate", "certification", MEETS, "", ["X1/E2"])])
    assert verdict(both) == MEETS
