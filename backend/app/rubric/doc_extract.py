"""Text-first document reading, page-numbered and cached per job.

Ported from Bihar iTES ``ites-cli/lib/doc_extract.py``: every PDF page's typed text is taken with PyMuPDF; only a
page whose typed text is thin, or whose embedded image carries content the typed text does not
(``_needs_image_read``), goes to the two image readers (``page_reader.read_page``). Typed and image text are merged
(``_merge``). The page cache never stores a failed page, so a failed page is read again on the next run.

HTML amendments become text by stripping tags; TXT files are read as is (form feeds split pages).
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import html as html_lib
import json
import os
import atexit
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable

import pymupdf as fitz

from . import page_reader
from .gateway import Gateway

READER_VERSION = "rubric-read-v1"

_CERT_WORDS = re.compile(
    r"(?i)(certificate|certified|chartered accountant|udin|iso\s*[\d/]|cmmi|registration|udyam|udyog|nsic|"
    r"receipt|transaction|utr|bank guarantee|demand draft|work order|purchase order|completion|turnover|"
    r"audited|balance sheet|power of attorney|affidavit|gst|pan\b|incorporation|experience)"
)
_SIG_RE = re.compile(r"(?is)(Signature Not Verified|Digitally signed by[^\n]*|Date:\s*[\d.\-: ]+IST|Location:\s*[^\n]*)")


def _image_ratio(page: fitz.Page) -> float:
    rect = page.rect
    page_area = max(rect.width * rect.height, 1.0)
    img_area = 0.0
    try:
        for info in page.get_image_info(xrefs=False):
            bbox = info.get("bbox")
            if bbox:
                x0, y0 = max(bbox[0], rect.x0), max(bbox[1], rect.y0)
                x1, y1 = min(bbox[2], rect.x1), min(bbox[3], rect.y1)
                img_area += max(0.0, x1 - x0) * max(0.0, y1 - y0)
    except Exception:  # noqa: BLE001
        pass
    return min(img_area / page_area, 1.0)


def _needs_image_read(cleaned: str, img_ratio: float, ocr_min_chars: int = 80) -> bool:
    """Read the page image when typed text is thin, or when an embedded image carries content the typed text
    does not. A page whose typed text covers it is not re-read just because it has a logo or letterhead."""
    n = len(cleaned)
    if n < ocr_min_chars:
        return True
    if img_ratio >= 0.5 and n < 2000:
        return True
    if img_ratio >= 0.25 and n < 1200:
        return True
    if img_ratio >= 0.10 and n < 1200 and _CERT_WORDS.search(cleaned):
        return True
    return False


def _merge(digital: str, image_txt: str) -> str:
    d = (digital or "").strip()
    o = (image_txt or "").strip()
    if o == page_reader.FAILED:
        o = ""
    if not d or len(_SIG_RE.sub("", d).strip()) < 40:
        return o or d
    if not o:
        return d
    return f"{d}\n\n[Text read from the image on this page]\n{o}"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class PageCache:
    """Per-job page cache: {page_number: record} per file content hash. Failed pages, and pages with an unread picture, are never stored."""

    def __init__(self, directory: Path):
        self.directory = directory

    def _path(self, sha: str) -> Path:
        return self.directory / f"{sha[:24]}-{READER_VERSION}.json"

    def load(self, sha: str) -> dict[int, dict[str, Any]]:
        path = self._path(sha)
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {int(k): v for k, v in data.items() if isinstance(v, dict) and v.get("method") != "read_failed" and not v.get("pictures_failed")}

    def save(self, sha: str, pages: list[dict[str, Any]]) -> None:
        good = {str(p["page"]): p for p in pages if p.get("method") != "read_failed" and not p.get("pictures_failed")}
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self._path(sha)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)


def html_to_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>", " ", raw)
    t = re.sub(r"(?i)<\s*br\s*/?>|</\s*(p|div|tr|li|h\d|table|section)\s*>", "\n", t)
    t = re.sub(r"(?i)</\s*t[dh]\s*>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html_lib.unescape(t)
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def read_text_file(path: Path) -> list[dict[str, Any]]:
    raw = path.read_bytes().decode("utf-8", errors="replace")
    text = html_to_text(raw) if path.suffix.lower() in {".html", ".htm"} else raw
    chunks = text.split("\f") if "\f" in text else [text]
    return [{"file": path.name, "page": i, "method": "digital", "text": c.strip(), "typed": c.strip()}
            for i, c in enumerate(chunks, 1)]


# C7: Word / OpenDocument / RTF tenders are converted to PDF by LibreOffice and read like any PDF. Pages keep the
# ORIGINAL file name and use the converted PDF's page numbers (the benchmark scorer resolves Word citations with the
# same conversion).
WORD_SUFFIXES = {".docx", ".doc", ".odt", ".rtf"}
CONVERT_TIMEOUT_SECONDS = 300
_CONVERTED: dict[str, Path] = {}  # original file hash -> converted PDF (this process)
_TMP_DIRS: list[Path] = []


class DocumentConversionError(RuntimeError):
    """A Word-type file could not be converted to PDF (LibreOffice missing, failed or timed out)."""


@atexit.register
def _cleanup_converted() -> None:
    for d in _TMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)


def convert_to_pdf(path: Path) -> Path:
    """The PDF LibreOffice makes from a .docx / .doc / .odt / .rtf file (converted once per process per content)."""
    sha = file_sha256(path)
    done = _CONVERTED.get(sha)
    if done is not None and done.is_file():
        return done
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise DocumentConversionError(f"{path.name}: LibreOffice (soffice) is not installed, so the Word file cannot "
                                      "be converted to PDF")
    out = Path(tempfile.mkdtemp(prefix="tender-word-"))
    _TMP_DIRS.append(out)
    src = out / f"in{path.suffix.lower()}"  # a plain name: soffice output is <stem>.pdf
    shutil.copyfile(path, src)
    cmd = [soffice, f"-env:UserInstallation={(out / 'profile').as_uri()}", "--headless", "--convert-to", "pdf",
           "--outdir", str(out), str(src)]  # own profile: parallel conversions do not lock each other out
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=CONVERT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise DocumentConversionError(f"{path.name}: LibreOffice did not finish converting it to PDF within "
                                      f"{CONVERT_TIMEOUT_SECONDS} s") from error
    pdf = out / "in.pdf"
    if res.returncode != 0 or not pdf.is_file() or pdf.stat().st_size == 0:
        detail = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise DocumentConversionError(f"{path.name}: LibreOffice could not convert it to PDF (exit {res.returncode}: "
                                      f"{detail[0][:200]})")
    _CONVERTED[sha] = pdf
    return pdf


def pdf_page_count(path: Path) -> int:
    with fitz.open(str(path)) as doc:
        return len(doc)


def extract_pdf_pages(
    pdf_path: Path,
    cache: PageCache | None,
    gateway_factory: Callable[[], Gateway] | None,
    max_workers: int = 1,
    on_page: Callable[[dict[str, Any]], None] | None = None,
    reader: Callable[..., dict] = page_reader.read_page,
    display_name: str | None = None,
    cache_key: str | None = None,
) -> list[dict[str, Any]]:
    """Return [{file, page, method, text, typed, unconfirmed, clarity, notes}] for every page of the PDF.
    ``display_name`` is the file name pages cite (a converted Word file keeps its own name); ``cache_key`` replaces
    the PDF's hash as the page-cache key (a conversion's bytes differ from run to run, the original's do not)."""
    sha = cache_key or file_sha256(pdf_path)
    name = display_name or pdf_path.name
    cached = cache.load(sha) if cache else {}
    pages: list[dict[str, Any]] = []
    need: list[int] = []
    with fitz.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc):
            if (i + 1) in cached:
                rec = dict(cached[i + 1], file=name, path=str(pdf_path))
                pages.append(rec)
                if on_page:
                    on_page(rec)
                continue
            txt = page.get_text("text").strip()
            cleaned = _SIG_RE.sub("", txt).strip()
            if _needs_image_read(cleaned, _image_ratio(page)):
                pages.append({"file": name, "page": i + 1, "method": "pending_ocr", "text": txt, "typed": txt,
                              "path": str(pdf_path)})
                need.append(i)
            else:
                rec = {"file": name, "page": i + 1, "method": "digital", "text": txt, "typed": txt,
                       "path": str(pdf_path), "sorted": page.get_text("text", sort=True).strip()}
                pages.append(rec)
                if on_page:
                    on_page(rec)
    if need:
        gw = gateway_factory() if gateway_factory else None

        def one(idx: int) -> tuple[int, dict]:
            if gw is None:
                return idx, {"method": "read_failed", "text": pages[idx]["typed"], "notes": ["no image reader"]}
            return idx, reader(str(pdf_path), idx, pages[idx]["typed"], gw)

        # the gateway belongs to the caller (shared telemetry); it is not closed here
        with cf.ThreadPoolExecutor(max_workers=max(1, max_workers)) as ex:
            for idx, res in ex.map(one, need):
                rec = pages[idx]
                typed = rec["typed"]
                typed_ok = len(_SIG_RE.sub("", typed).strip()) >= 40
                if res["method"] == "read_failed":
                    rec["text"], rec["method"] = typed, "read_failed"
                else:
                    rec["text"] = _merge(typed, res["text"]) if typed_ok else res["text"]
                    rec["method"] = ("merged" if typed_ok else "read2") if res["method"] != "unclear" else "unclear"
                rec["unconfirmed"] = res.get("unconfirmed", [])
                rec["clarity"] = res.get("clarity")
                rec["tesseract_used"] = res.get("tesseract_used", False)
                rec["notes"] = res.get("notes", [])
                for k in ("pictures_failed", "pictures_skipped"):
                    if res.get(k):
                        rec[k] = res[k]
                rec["timings"] = res.get("timings", {})
                if on_page:
                    on_page(rec)
    if cache:
        cache.save(sha, pages)
    return pages


# Letter pairs that Word's PDF export maps to one odd character: "disquali\u03d0ication", "Corpora\u019fon", "a\u01a9ached"
_GLYPHS = {"\u03d0": "f", "\u019f": "ti", "\u01a9": "tt", "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
_GLYPH = re.compile("(?<=[A-Za-z])[\u03d0\u019f\u01a9\ufb00-\ufb04]|[\u03d0\u019f\u01a9\ufb00-\ufb04](?=[a-z])")


def fix_glyphs(text: str | None) -> str | None:
    """Words as printed: ligature characters inside or at the start of a Latin word become their letters."""
    return _GLYPH.sub(lambda m: _GLYPHS[m.group(0)], text) if text else text


def read_document(path: Path, cache: PageCache | None, gateway_factory: Callable[[], Gateway] | None,
                  max_workers: int = 1, on_page: Callable[[dict[str, Any]], None] | None = None,
                  reader: Callable[..., dict] = page_reader.read_page) -> list[dict[str, Any]]:
    pages = _read_document(path, cache, gateway_factory, max_workers, on_page, reader)
    for p in pages:
        for k in ("text", "typed", "sorted"):
            if p.get(k):
                p[k] = fix_glyphs(p[k])
    return pages


def _read_document(path: Path, cache: PageCache | None, gateway_factory: Callable[[], Gateway] | None,
                  max_workers: int = 1, on_page: Callable[[dict[str, Any]], None] | None = None,
                  reader: Callable[..., dict] = page_reader.read_page) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".pdf":
        return extract_pdf_pages(path, cache, gateway_factory, max_workers, on_page, reader)
    if path.suffix.lower() in WORD_SUFFIXES:  # never read as text: converted, or a DocumentConversionError
        pdf = convert_to_pdf(path)
        return extract_pdf_pages(pdf, cache, gateway_factory, max_workers, on_page, reader, display_name=path.name,
                                 cache_key=f"word-{file_sha256(path)}")
    pages = read_text_file(path)
    for p in pages:
        if on_page:
            on_page(p)
    return pages


def text_signature(pages: list[dict[str, Any]]) -> str:
    """iTES dedup: hash of the page text only, whitespace removed (same notice uploaded under two names)."""
    return hashlib.sha1(re.sub(r"\s+", "", "".join(p.get("text") or "" for p in pages)).encode()).hexdigest()
