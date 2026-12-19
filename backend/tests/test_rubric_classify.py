"""File classification, HTML/TXT reading, amendment dedup and ordering."""
from __future__ import annotations

from pathlib import Path

import pymupdf

from backend.app.rubric import doc_extract
from backend.app.rubric.classify import TenderFile, classify, order_amendments


def _pdf(path: Path, first_page: str, pages: int = 1) -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_textbox(pymupdf.Rect(40, 40, 560, 800), first_page if i == 0 else "Body text. " * 30, fontsize=9)
    doc.save(path)
    doc.close()
    return path


def test_labelled_uploads_keep_the_users_label(tmp_path: Path):
    a = TenderFile(_pdf(tmp_path / "corrigendum-1.pdf", "Request for proposal " * 10), "rfp", 0)
    b = TenderFile(_pdf(tmp_path / "main.pdf", "Corrigendum No. 1 " * 10), "amendment", 1)
    base, amend = classify([a, b])
    assert base == [a] and amend == [b]
    assert a.classified_by == "uploaded in the RFP field" and b.classified_by == "uploaded in the amendment field"


def test_unlabelled_files_use_name_and_first_page_heuristics(tmp_path: Path):
    rfp = TenderFile(_pdf(tmp_path / "RFP_document.pdf", "Request for proposal " * 20, pages=20), "unlabelled", 0)
    by_name = TenderFile(_pdf(tmp_path / "Pre-bid replies.pdf", "Answers " * 20), "unlabelled", 1)
    by_token = TenderFile(_pdf(tmp_path / "tender_DateExt2.pdf", "Revised schedule " * 20), "unlabelled", 2)
    by_text = TenderFile(_pdf(tmp_path / "scan0042.pdf", "MINUTES OF the pre-bid meeting held on 10.10.2026 " * 3), "unlabelled", 3)
    notice = TenderFile(_pdf(tmp_path / "public notice.pdf", "Public notice " * 20), "unlabelled", 4)
    html = tmp_path / "eproc page.html"
    html.write_text("<html><body><p>Bid Submission Due Date 11-12-2026</p></body></html>")
    html_file = TenderFile(html, "unlabelled", 5)
    base, amend = classify([rfp, by_name, by_token, by_text, notice, html_file])
    assert base == [rfp]
    assert set(f.name for f in amend) == {"Pre-bid replies.pdf", "tender_DateExt2.pdf", "scan0042.pdf",
                                          "public notice.pdf", "eproc page.html"}
    assert by_text.classified_by == "short file whose first page reads like an amendment"
    # "dated" / "updated" in a name is not an amendment token
    upd = TenderFile(_pdf(tmp_path / "RFP updated.pdf", "Request for proposal " * 20), "unlabelled", 0)
    assert classify([upd])[0] == [upd]


def test_html_becomes_text_by_stripping_tags(tmp_path: Path):
    p = tmp_path / "n.html"
    p.write_text("<html><head><style>.x{}</style><script>var a=1;</script></head><body><table><tr><td>Bid Open Date</td>"
                 "<td>14-12-2026&nbsp;05:00 PM</td></tr></table><p>Tender&amp;Notice</p></body></html>")
    pages = doc_extract.read_text_file(p)
    assert len(pages) == 1 and pages[0]["method"] == "digital"
    assert "Bid Open Date 14-12-2026 05:00 PM" in pages[0]["text"] and "Tender&Notice" in pages[0]["text"]
    assert "var a" not in pages[0]["text"] and ".x{}" not in pages[0]["text"]


def test_duplicate_amendments_are_detected_by_text_hash(tmp_path: Path):
    a = tmp_path / "CorrigendumI.txt"
    b = tmp_path / "DateI.txt"
    a.write_text("Corrigendum I\nLast date 11.11.2026")
    b.write_text("Corrigendum  I\n\nLast date 11.11.2026\n")  # same text, different whitespace
    assert doc_extract.text_signature(doc_extract.read_text_file(a)) == doc_extract.text_signature(doc_extract.read_text_file(b))


def test_amendments_ordered_by_publication_date_with_recorded_basis(tmp_path: Path):
    late = TenderFile(tmp_path / "notice-b.txt", "amendment", 0)
    early = TenderFile(tmp_path / "notice-a.txt", "amendment", 1)
    ordered = order_amendments([late, early], {"notice-b.txt": "Date extension notice published 10-11-2026",
                                               "notice-a.txt": "Date extension notice published 29-10-2026"})
    assert ordered == [early, late]
    assert early.published_basis.startswith("text: ")
    by_name = TenderFile(tmp_path / "corr_05.12.2026.pdf", "amendment", 0)
    undated = TenderFile(tmp_path / "corr.pdf", "amendment", 1)
    ordered = order_amendments([undated, by_name], {})
    assert ordered == [by_name, undated]  # upload order when any amendment has no date
    assert "upload order" in undated.published_basis
