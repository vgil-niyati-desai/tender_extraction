"""C7: Word / OpenDocument / RTF tenders are converted to PDF by LibreOffice and read like any PDF, citing the
original file name; a failed conversion is a clear document error, never a silent drop or a text read."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from backend.app.rubric import doc_extract
from backend.app.rubric.doc_extract import DocumentConversionError, convert_to_pdf, read_document

SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")
TEXT = ("1.1 The Bidder shall have an average annual turnover of Rs 5 crore in the last three financial years.\n"
        "1.2 The Bidder shall not be blacklisted by any Government department.\n")


def _make_docx(tmp: Path) -> Path:
    """A tiny .docx made by LibreOffice from a text file (no tender documents)."""
    src = tmp / "tiny.txt"
    src.write_text(TEXT, encoding="utf-8")
    subprocess.run([SOFFICE, f"-env:UserInstallation={(tmp / 'p').as_uri()}", "--headless", "--convert-to",
                    "docx:MS Word 2007 XML", "--outdir", str(tmp), str(src)], capture_output=True, timeout=180, check=True)
    out = tmp / "Tender Document.docx"
    (tmp / "tiny.docx").rename(out)
    return out


@pytest.mark.skipif(not SOFFICE, reason="LibreOffice is not installed")
def test_a_docx_is_converted_and_read_under_its_own_name(tmp_path):
    docx = _make_docx(tmp_path)
    assert docx.read_bytes()[:2] == b"PK"
    cache = doc_extract.PageCache(tmp_path / "cache")
    pages = read_document(docx, cache, None)
    assert [p["page"] for p in pages] == [1] and all(p["file"] == "Tender Document.docx" for p in pages)
    assert pages[0]["method"] == "digital" and "average annual turnover of Rs 5 crore" in pages[0]["text"]
    assert "PK" not in pages[0]["text"][:10]  # not the zip bytes
    assert Path(pages[0]["path"]).suffix == ".pdf"  # images / tables come from the converted PDF
    # the page cache is keyed by the original file, so a second read (a new conversion) hits it
    again = read_document(docx, cache, None)
    assert again[0]["text"] == pages[0]["text"]
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1


def test_a_failed_conversion_is_a_clear_error_never_a_text_read(tmp_path, monkeypatch):
    bad = tmp_path / "Tender.docx"
    bad.write_bytes(b"PK\x03\x04 not really a document")
    monkeypatch.setattr(doc_extract.shutil, "which", lambda _name: None)
    with pytest.raises(DocumentConversionError, match="LibreOffice \\(soffice\\) is not installed"):
        read_document(bad, None, None)
    with pytest.raises(DocumentConversionError):
        convert_to_pdf(bad)


@pytest.mark.skipif(not SOFFICE, reason="LibreOffice is not installed")
def test_an_unconvertible_file_reports_what_failed(tmp_path):
    bad = tmp_path / "Broken.doc"
    bad.write_bytes(b"\x00\x01garbage" * 10)
    try:
        pages = read_document(bad, None, None)
    except DocumentConversionError as error:
        assert "Broken.doc" in str(error)
    else:  # LibreOffice may render garbage as a page: it must still be read from a PDF, under the original name
        assert all(p["file"] == "Broken.doc" for p in pages)


def test_word_amendment_that_cannot_be_converted_is_a_recorded_document_error(tmp_path, monkeypatch):
    from backend.app.rubric import pipeline
    from backend.app.rubric.classify import TenderFile

    rfp = tmp_path / "rfp.txt"
    rfp.write_text("RFP text " * 20)
    corr = tmp_path / "Corrigendum.docx"
    corr.write_bytes(b"PK\x03\x04x")
    monkeypatch.setattr(doc_extract.shutil, "which", lambda _name: None)

    class Stop(Exception):
        pass

    def boom(*a, **k):
        raise Stop

    monkeypatch.setattr(pipeline, "build_context", boom)  # stop right after reading
    files = [TenderFile(rfp, "rfp", 0), TenderFile(corr, "amendment", 1)]
    from rubric_helpers import make_settings
    from backend.app.rubric.metrics import Metrics

    m = Metrics()
    with pytest.raises(Stop):
        pipeline.run_pipeline(files, make_settings(), cache_dir=None, gateway=lambda: None, metrics=m)
    [entry] = [f for f in m.files if f["file"] == "Corrigendum.docx"]
    assert "not installed" in entry["error"] and entry["pages"] == 0


def test_a_word_base_document_that_cannot_be_converted_stops_the_job_clearly(tmp_path, monkeypatch):
    from backend.app.rubric import pipeline
    from backend.app.rubric.classify import TenderFile
    from backend.app.rubric.extract import RubricError
    from rubric_helpers import make_settings

    rfp = tmp_path / "RFP.docx"
    rfp.write_bytes(b"PK\x03\x04x")
    monkeypatch.setattr(doc_extract.shutil, "which", lambda _name: None)
    with pytest.raises(RubricError, match="base document could not be read: RFP.docx: LibreOffice"):
        pipeline.run_pipeline([TenderFile(rfp, "rfp", 0)], make_settings(), cache_dir=None, gateway=lambda: None)
