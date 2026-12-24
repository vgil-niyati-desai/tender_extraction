"""Two-reader page reading: combine / UNCONF marks, Tesseract tie-break, loops, refusals, band retry (mocked HTTP)."""
from __future__ import annotations

from pathlib import Path

from backend.app.rubric import doc_extract, page_reader
from backend.app.rubric.page_reader import UNCONF, bad_reading, combine, mark_unconfirmed, trim_loop
import pytest
from rubric_helpers import Recorder, completion, make_settings, scanned_pdf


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


def test_c8_tesseract_adds_hindi_only_on_devanagari_pages(monkeypatch):
    monkeypatch.setattr(page_reader, "_LANGS", {"eng", "hin", "osd"})
    assert page_reader.tesseract_langs_for("EMD Rs. 15,00,000 Date 11.12.2026") == ["eng"]
    assert page_reader.tesseract_langs_for("बोलीदाता का टर्नओवर Rs. 5 crore") == ["eng", "hin+eng"]
    monkeypatch.setattr(page_reader, "_LANGS", {"eng"})  # no Hindi data installed: English only, no error
    assert page_reader.tesseract_langs_for("बोलीदाता") == ["eng"]


def test_c8_read_page_gives_tesseract_the_readers_text(tmp_path):
    pdf = tmp_path / "p.pdf"
    doc = __import__("pymupdf").open()
    doc.new_page()
    doc.save(pdf)
    seen = []

    def tess(path, idx, hint=""):
        seen.append(hint)
        return ""

    rec = Recorder([completion("अंतिम तिथि Date 11.12.2026"), completion("अंतिम तिथि Date 11.12.2O26")])
    with rec.gateway(make_settings()) as gw:
        page_reader.read_page(str(pdf), 0, "", gw, tesseract=tess)
    assert seen and "अंतिम तिथि" in seen[0]


@pytest.mark.skipif(not __import__("shutil").which("tesseract"), reason="Tesseract is not installed")
def test_c8_bilingual_page_is_read_in_both_scripts_and_keeps_latin_digits(tmp_path):
    if "hin" not in page_reader.tesseract_langs():
        pytest.skip("Hindi data is not installed")
    import pymupdf

    fonts = [f for f in ("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
                         "/usr/share/fonts/opentype/noto/NotoSansDevanagari-Regular.ttf") if __import__("os").path.exists(f)]
    if not fonts:
        pytest.skip("no Devanagari font")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="deva", fontfile=fonts[0])
    page.insert_text((60, 100), "सूचना", fontname="deva", fontsize=28)
    page.insert_text((60, 160), "EMD Rs. 2,00,000 Last date 11.12.2026", fontsize=16)
    img = pymupdf.open()
    ip = img.new_page(width=page.rect.width, height=page.rect.height)
    ip.insert_image(ip.rect, pixmap=page.get_pixmap(dpi=200))
    pdf = tmp_path / "bilingual.pdf"
    img.save(pdf)
    out = page_reader.tesseract_text(str(pdf), 0, "सूचना")
    assert "11.12.2026" in out and "2,00,000" in out  # the English pass keeps the Latin digits
    assert __import__("re").search(r"[ऀ-ॿ]", out)  # the Hindi pass reads Devanagari


@pytest.mark.parametrize("failing", ["main", "check"])
def test_a_picture_a_reader_failed_on_is_never_dropped_silently(tmp_path: Path, monkeypatch, failing):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Notice 2026"])
    box = (0.1, 0.5, 0.9, 0.9)
    monkeypatch.setattr(page_reader, "figure_boxes", lambda *_a, **_k: [box])

    def both(gw, pdf_path, page_idx, clip, timings=None):
        if clip != box:
            return "Notice 2026 ![stamp](x.png)", "Notice 2026"
        return (page_reader.FAILED, "Fee 4500") if failing == "main" else ("Fee 4500", page_reader.FAILED)

    monkeypatch.setattr(page_reader, "_both", both)
    res = page_reader.read_page(str(pdf), 0, "", None, tesseract=lambda *_a: "")
    assert res["pictures_failed"] == 1 and page_reader.PICTURE_ONE_READER in res["text"] and "4500" + UNCONF in res["text"]  # what one reader read stays, unconfirmed
    assert any("one reader only" in n for n in res["notes"]) and res["unconfirmed"] == ["4500"]

    cache = doc_extract.PageCache(tmp_path / "cache")
    pages = doc_extract.extract_pdf_pages(pdf, cache, lambda: object())
    assert pages[0]["pictures_failed"] == 1 and cache.load(doc_extract.file_sha256(pdf)) == {}  # read again next run
    monkeypatch.setattr(page_reader, "_both", lambda gw, p, i, clip, timings=None: ("Fee 4500", "Fee 4500") if clip == box else ("Notice 2026 ![stamp](x.png)", "Notice 2026"))
    again = doc_extract.extract_pdf_pages(pdf, cache, lambda: object())
    assert "Fee 4500" in again[0]["text"] and "pictures_failed" not in again[0] and set(cache.load(doc_extract.file_sha256(pdf))) == {1}


def test_refused_and_surplus_pictures_are_named_and_a_photo_is_not(tmp_path: Path, monkeypatch):
    pdf = scanned_pdf(tmp_path / "scan.pdf", ["Notice 2026"])

    def read(answers, pictures=1):
        monkeypatch.setattr(page_reader, "figure_boxes", lambda *_a, **_k: [(0.1, 0.1 * n, 0.9, 0.1 * n + 0.09) for n in range(pictures)])
        monkeypatch.setattr(page_reader, "_both", lambda *_a, **_k: answers)
        return page_reader.add_picture_text({"text": "page"}, str(pdf), 0, None)

    res = read(("I am sorry, I cannot read this image", "I can't help with that"))
    assert res["pictures_failed"] == 1 and page_reader.PICTURE_UNREAD in res["text"]
    assert read((page_reader.FAILED, page_reader.FAILED))["pictures_failed"] == 1
    for one in (("I am sorry, I cannot read this image", ""), ("", "I am sorry, I cannot read this image")):
        assert read(one)["pictures_failed"] == 1 and page_reader.PICTURE_UNREAD in read(one)["text"]
    assert "Fee 4500" in read(("Fee 4500", "I am sorry, I cannot read this image"))["text"]
    assert read(("", "")) == {"text": "page"}
    res = read(("Fee 4500", "Fee 4500"), pictures=5)
    assert res["pictures_read"] == 3 and res["pictures_skipped"] == 2 and "2 more picture(s)" in res["text"] and "pictures_failed" not in res
