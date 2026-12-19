"""Two-reader page reading: combine / UNCONF marks, Tesseract tie-break, loops, refusals, band retry (mocked HTTP)."""
from __future__ import annotations

from pathlib import Path

from backend.app.rubric import doc_extract, page_reader
from backend.app.rubric.page_reader import UNCONF, bad_reading, combine, mark_unconfirmed, trim_loop
from rubric_helpers import Recorder, completion, scanned_pdf


def test_value_seen_by_one_reader_is_marked_unconfirmed():
    main = "Amount Rs. 1,39,000 paid on 05.06.2025 vide UTR 998877665544"
    check = "Amount Rs 139000 paid on 05-06-2025 vide UTR 998877665500"
    res = combine(main, check)
    # same value written differently counts as agreement; a differing UTR does not
    assert "1,39,000" in res["text"] and f"1,39,000{UNCONF}" not in res["text"]
    assert f"05.06.2025{UNCONF}" not in res["text"]
    assert f"998877665544{UNCONF}" in res["text"]
    assert res["unconfirmed"] == ["998877665544"]


def test_typed_text_confirms_values_and_short_numbers_are_ignored():
    marked, flagged = mark_unconfirmed("Pages 12 and 2026-27 ref 4455", {"2026-27"})
    assert flagged == ["4455"] and "12" in marked and f"2026-27{UNCONF}" not in marked
    res = combine("Ref NIT/BSEDC/08/27/2026-27", "", typed="Ref NIT/BSEDC/08/27/2026-27 typed header long enough here")
    assert res["unconfirmed"] == []


def test_unclear_page_gets_a_note_instead_of_a_guess():
    main = "\n".join(f"Value {1000 + i}" for i in range(8))
    check = "\n".join(f"Value {5000 + i}" for i in range(8))
    res = combine(main, check)
    assert res["method"] == "unclear" and res["text"].startswith(page_reader.UNCLEAR_NOTE)


def test_both_readers_failing_is_a_failed_read():
    assert combine("", "I am sorry, I cannot read this")["method"] == "read_failed"


def test_bad_reading_and_trim_loop():
    assert bad_reading("") == "empty"
    assert bad_reading("I cannot help with that image") == "refusal"
    loop = "\n".join(["Header", "Body"] + ["| a | b |"] * 60)
    assert bad_reading(loop) == "loop"
    trimmed = trim_loop(loop)
    assert trimmed.count("| a | b |") <= 4 and trimmed.startswith("Header")
    assert bad_reading("A normal page\nwith two lines") == ""


def _page_script(main_texts: list[tuple[str, str]], check_texts: list[tuple[str, str]]):
    """Answer main / check reader calls in order with (content, finish_reason)."""
    queues = {page_reader.MAIN_MODEL: list(main_texts), page_reader.CHECK_MODEL: list(check_texts)}

    def script(body, _i):
        content, finish = queues[body["model"]].pop(0)
        return completion(content, finish=finish, model=body["model"])

    return script


def test_tesseract_breaks_the_tie_on_a_disputed_value(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["EMD Rs. 15,00,000", "Date 11.12.2026"])
    rec = Recorder(_page_script([("EMD Rs. 15,00,000\nDate 11.12.2026", "stop")],
                                [("EMD Rs. 15,00,000\nDate 11.12.2028", "stop")]))
    with rec.gateway() as gw:
        res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "EMD Rs. 15,00,000 Date 11.12.2026")
        calls = gw.calls
    assert res["tesseract_used"] is True and res["unconfirmed"] == []
    assert UNCONF not in res["text"]
    # both readers ran with thinking off; the main reader carried no prompt, the check reader the iTES prompt
    assert {c["model"] for c in calls} == {page_reader.MAIN_MODEL, page_reader.CHECK_MODEL}
    assert all(r["think"] is False for r in rec.requests)
    check_req = next(r for r in rec.requests if r["model"] == page_reader.CHECK_MODEL)
    assert check_req["messages"][0]["content"][1]["text"] == page_reader.CHECK_PROMPT


def test_without_tesseract_agreement_the_value_stays_unconfirmed(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Date 11.12.2026"])
    rec = Recorder(_page_script([("Date 11.12.2026", "stop")], [("Date 11.12.2028", "stop")]))
    with rec.gateway() as gw:
        res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "Date 1l.12.2O26")
    assert res["unconfirmed"] == ["11.12.2026"] and f"11.12.2026{UNCONF}" in res["text"]


def test_loop_is_read_again_once_at_higher_temperature(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Notice 2026"])
    loop = "\n".join(["Notice"] + ["| x |"] * 50)
    rec = Recorder(_page_script([(loop, "stop"), ("Notice No. 4521 of 2026", "stop")], [("Notice No. 4521 of 2026", "stop")]))
    with rec.gateway() as gw:
        res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "")
    main_temps = [r["temperature"] for r in rec.requests if r["model"] == page_reader.MAIN_MODEL]
    assert main_temps == [0.2, 0.5]
    assert "4521" in res["text"] and res["unconfirmed"] == []


def test_cut_off_page_is_read_again_as_bands(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Top line 1111", "Bottom line 2222"])
    rec = Recorder(_page_script(
        [("Top line 1111 ...", "length"), ("Top line 1111", "stop"), ("Bottom line 2222", "stop")],
        [("Top line 1111\nBottom line 2222", "stop")]))
    with rec.gateway() as gw:
        res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "")
        purposes = [c["purpose"] for c in gw.calls]
    assert res["method"] == "read2" and "Top line 1111\nBottom line 2222" in res["text"]
    assert purposes.count("ocr_main_band") == 2


def test_bands_still_cut_off_make_a_failed_read_never_partial_text(tmp_path: Path):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Long table"])
    rec = Recorder(_page_script([("partial", "length")] * 7, [("Long table", "stop")]))
    with rec.gateway() as gw:
        res = page_reader.read_page(str(pdf), 0, "", gw, tesseract=lambda *_a: "")
    assert res["method"] == "read_failed" and "partial" not in res["text"]


def test_text_first_reading_sends_only_image_pages_and_never_caches_failed_pages(tmp_path: Path):
    import pymupdf

    path = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_textbox(pymupdf.Rect(40, 40, 560, 800), "Typed page with plenty of text. " * 20, fontsize=9)
    doc.new_page()  # no text layer at all: needs an image read
    doc.save(path)
    doc.close()
    cache = doc_extract.PageCache(tmp_path / "cache")
    calls = []

    def failing_reader(pdf, idx, typed, gw):
        calls.append(idx)
        return {"method": "read_failed", "text": "", "notes": ["reader unavailable"]}

    pages = doc_extract.extract_pdf_pages(path, cache, lambda: object(), reader=failing_reader)
    assert [p["method"] for p in pages] == ["digital", "read_failed"] and calls == [1]
    assert set(cache.load(doc_extract.file_sha256(path))) == {1}  # the failed page was not cached

    def good_reader(pdf, idx, typed, gw):
        calls.append(idx)
        return {"method": "read2", "text": "Scanned notice 2026", "unconfirmed": [], "clarity": 1.0}

    pages = doc_extract.extract_pdf_pages(path, cache, lambda: object(), reader=good_reader)
    assert [p["method"] for p in pages] == ["digital", "read2"] and calls == [1, 1]
    assert set(cache.load(doc_extract.file_sha256(path))) == {1, 2}
    doc_extract.extract_pdf_pages(path, cache, lambda: object(), reader=good_reader)
    assert calls == [1, 1]  # fully cached now: no further image reads


def test_needs_image_read_rules():
    assert doc_extract._needs_image_read("short", 0.0)
    assert not doc_extract._needs_image_read("x" * 3000, 0.9)
    assert doc_extract._needs_image_read("x" * 900, 0.3)
    assert doc_extract._needs_image_read("Turnover certificate " * 20, 0.12)
    assert not doc_extract._needs_image_read("Plain paragraph text " * 20, 0.12)
