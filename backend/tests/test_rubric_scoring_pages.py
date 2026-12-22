"""The tq section keeps the marks table's pages under a tight context budget (Qwen 58K cap). No model calls."""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from backend.app.rubric.extract import (CHARS_PER_TOKEN, SECTION_ANCHORS, SECTION_INSTRUCTIONS, DETAILS_MUST,
                                        build_section_contexts,
                                        input_budget_tokens, marks_table_keys, select_rfp_key_pages, tq_page_images)
from backend.app.rubric.prompt import SYSTEM, build_user
from rubric_helpers import make_settings

F = "RFP.pdf"
FILLER = "The Authority reserves the right to verify any information furnished by the Bidder. " * 22
PROSE = ("Technical evaluation of the proposals shall be carried out by the committee. Key personnel and their "
         "curriculum vitae shall be assessed for the technical score. ")
TABLE_HEAD = "16. Technical Proposal\nScoring\nS.\nNo\nParameter\nMax.\nMark\ns\nI.\nSimilar Assignment Experience\n10\n"
TABLE_ROWS = "{n}\nTeam member {n}: minimum qualification B.E./B.Tech with {n} years of relevant experience\n{n}\n"


def long_tender(table_at: int = 120, pages: int = 160) -> list[dict]:
    """A long RFP whose high-ranking prose pages come first and whose scoring table (header broken over lines, as
    PDF text often is) starts on ``table_at`` and continues on the next four pages, which carry no keywords."""
    out = []
    for n in range(1, pages + 1):
        if n == table_at:
            text = TABLE_HEAD + TABLE_ROWS.format(n=1) + FILLER
        elif table_at < n <= table_at + 4:
            text = TABLE_ROWS.format(n=n - table_at + 1) * 4 + FILLER
        elif n % 2 == 0 and n < table_at:
            text = PROSE + FILLER
        else:
            text = FILLER
        out.append({"file": F, "page": n, "text": f"Page {n}\n{text}"})
    return out


def sent(user: str) -> set[int]:
    return {int(p) for p in re.findall(r"\n=== \[RFP\.pdf p\.(\d+)\] ===\n", user)}


def capped():
    return make_settings(rubric_mode="sectioned", rubric_context_tokens=58000, rubric_tq_images=False)


def test_scoring_table_behind_higher_ranked_pages_is_sent_with_its_continuation():
    pages = long_tender()
    table = {120, 121, 122, 123, 124}
    assert marks_table_keys(pages) == {(F, n) for n in table}
    ctx = build_section_contexts(pages, [], capped())["tq"]
    assert ctx.mode == "key_pages" and table <= sent(ctx.user)
    # without the marks-table ordering the same room drops the table (the bug this guards against)
    room = int(input_budget_tokens(capped()) * CHARS_PER_TOKEN) - len(SYSTEM) - len(build_user("", "")) \
        - len(SECTION_INSTRUCTIONS["tq"])
    old = select_rfp_key_pages(pages, max_chars=room, anchors=SECTION_ANCHORS["tq"], front_bonus=False)
    assert not table & sent(old)
    assert sent(old) - sent(ctx.user)  # the table displaced lower-priority pages, not the budget


def test_budget_is_respected():
    pages = long_tender()
    cfg = capped()
    ctx = build_section_contexts(pages, [], cfg)["tq"]
    assert ctx.estimated_input_tokens <= input_budget_tokens(cfg)
    assert len(sent(ctx.user)) < len(pages)


def test_other_sections_and_short_tenders_unchanged():
    pages = long_tender()
    cfg = capped()
    ctxs = build_section_contexts(pages, [], cfg)
    room = int(input_budget_tokens(cfg) * CHARS_PER_TOKEN) - len(SYSTEM) - len(build_user("", ""))
    for section in ("details", "pq"):  # no marks-table ordering outside tq: the same pages as the plain selection
        plain = select_rfp_key_pages(pages, max_chars=room - len(SECTION_INSTRUCTIONS[section]),
                                     anchors=SECTION_ANCHORS[section], front_bonus=section == "details",
                                     boost=DETAILS_MUST if section == "details" else None)
        assert sent(ctxs[section].user) == sent(plain)
    # a short tender is sent whole, exactly as before
    short = long_tender(table_at=8, pages=12)
    ctxs = build_section_contexts(short, [], cfg)
    assert all(c.mode == "full_text" and sent(c.user) == set(range(1, 13)) for c in ctxs.values())
    # no marks header: the ordering is the plain score order
    no_table = [p for p in long_tender() if p["page"] < 120]
    assert marks_table_keys(no_table) == set()
    assert select_rfp_key_pages(no_table, 60_000, SECTION_ANCHORS["tq"], False, first=set()) == \
        select_rfp_key_pages(no_table, 60_000, SECTION_ANCHORS["tq"], False)


def test_marks_header_variants_and_forms_are_skipped():
    def keys(text: str) -> set:
        return marks_table_keys([{"file": F, "page": 1, "text": text}])

    for head in ("Max Marks", "Maximum Marks", "Max. Marks", "MAX.\nMARK\nS", "Max mark"):
        assert keys(f"S.No Parameter {head}\n1 Experience 10") == {(F, 1)}, head
    assert keys("Marks obtained / CGPA") == set()
    assert keys("We, the Bank, do hereby irrevocably guarantee ... Max Marks") == set()  # a template form page


def test_images_show_the_marks_table_only_when_tq_is_key_pages(tmp_path: Path):
    pages = long_tender(table_at=30, pages=40)
    pdf = tmp_path / F
    doc = pymupdf.open()
    for p in pages:
        doc.new_page().insert_text((40, 60), p["text"][:200])
    doc.save(pdf)
    for p in pages:
        p["path"] = str(pdf)
    labels = [lab for lab, _ in tq_page_images(pages, table_first=True)]
    assert labels == [f"[{F} p.{n}]" for n in (30, 31, 32, 33)]
    plain = [lab for lab, _ in tq_page_images(pages)]
    assert plain != labels  # default (full text): the previous score order
