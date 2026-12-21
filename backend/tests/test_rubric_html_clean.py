from backend.app.rubric.html_clean import clean_rubric_text, strip_html
from backend.app.rubric.validate import norm


def test_tags_and_entities_removed():
    assert strip_html("<strong>Education:</strong> B.E. &amp; M.Tech") == "Education: B.E. & M.Tech"
    assert strip_html("Rs&nbsp;5&nbsp;Cr &gt; 3 &#8377; &#x20B9;") == "Rs 5 Cr > 3 ₹ ₹"
    assert strip_html('<span style="x">a</span><img src="i.png"/>b') == "ab"


def test_block_tags_become_separators():
    s = "<table><tr><td>1</td><td>Website</td></tr><tr><td>2</td><td>Fee</td></tr></table>"
    assert strip_html(s) == "1 Website\n2 Fee"
    assert strip_html("line one<br>line two<br/>three</p><p>four</li><li>five") == "line one\nline two\nthree\nfour\nfive"
    assert strip_html("a  <td>  b </td>   c") == "a b c"
    pretty = "dates:\n\n<table>\n  <tr>\n    <td>Start date</td>\n    <td>07-10-2026</td>\n  </tr>\n  <tr>\n    <td>End</td>\n    <td>09-10-2026</td>\n  </tr>\n</table>\n\nNext para"
    assert strip_html(pretty) == "dates:\nStart date 07-10-2026\nEnd 09-10-2026\nNext para"
    assert strip_html("Name <Employer> and <b>bold</b>") == "Name <Employer> and bold"  # placeholders are not tags


def test_comparison_operators_kept():
    for s in ("turnover > 5 Cr", "< 5%", "a <less than 5 and > 3", "x<y and y>z", "A&B Ltd", "1 < 2 > 0",
              "Turnover >= Rs. 5 Cr & net worth <Rs 2 Cr>"):
        assert strip_html(s) == s
    assert strip_html("<td>turnover > 5 Cr</td>") == "turnover > 5 Cr"


def test_untouched_strings_are_the_same_object():
    s = "Plain text\n\nwith   spacing kept"
    assert strip_html(s) is s


def test_pq_h9_style_quote():
    q = ("Digital Transformation Specialist:</strong> <strong>Education:</strong> Post-Graduate/Graduate in Data "
         "Analytics/Artificial Intelligence/ Data Science/IT,")
    out = strip_html(q)
    assert out == ("Digital Transformation Specialist: Education: Post-Graduate/Graduate in Data "
                   "Analytics/Artificial Intelligence/ Data Science/IT,")
    assert "<" not in out and ">" not in out
    assert norm(out) == norm(q)  # the evidence matcher sees the same text before and after
    span = "Digital Transformation Specialist:</strong>\n<strong>Education:</strong>\nPost-Graduate"
    assert strip_html(span) == "Digital Transformation Specialist:\nEducation:\nPost-Graduate"


def test_clean_rubric_text_scope():
    rubric = {
        "tender_meta": {"title": "A &amp; B", "field_sources": {"emd": [{"quote": "<b>EMD</b> Rs 5", "page": 3}]}},
        "pq_criteria": [{"id": "PQ-H9", "source_quote": "x:</strong> y", "clause_text": "<td>c</td>",
                         "requirement": "turnover > 5 Cr", "parts": [{"requirement": "<br>p", "source_quote": "q"}],
                         "source_spans": [{"file": "a<b>.pdf", "text": "t<br>u"}], "search_keywords": ["<b>k</b>"]}],
        "corrigenda_changes": [{"before": "<p>old</p>", "after": "new &amp; better"}],
        "ambiguities": [{"quote": "<i>q</i>", "issue": "ok"}],
        "extraction": {"calls": [{"text": "<b>keep</b>"}]},
        "validation": {"rows": [{"match": "<b>keep</b>"}]},
    }
    n = clean_rubric_text(rubric)
    assert n == 9
    pq = rubric["pq_criteria"][0]
    assert pq["source_quote"] == "x: y" and pq["clause_text"] == "c" and pq["requirement"] == "turnover > 5 Cr"
    assert pq["parts"][0]["requirement"] == "p"
    assert pq["source_spans"][0] == {"file": "a<b>.pdf", "text": "t\nu"}  # file names are not text
    assert pq["search_keywords"] == ["<b>k</b>"]  # not a quote field
    assert rubric["tender_meta"]["title"] == "A & B"
    assert rubric["tender_meta"]["field_sources"]["emd"][0]["quote"] == "EMD Rs 5"
    assert rubric["corrigenda_changes"][0] == {"before": "old", "after": "new & better"}
    assert rubric["ambiguities"][0]["quote"] == "q"
    assert rubric["extraction"]["calls"][0]["text"] == "<b>keep</b>"
    assert rubric["validation"]["rows"][0]["match"] == "<b>keep</b>"
    assert clean_rubric_text(rubric) == 0
