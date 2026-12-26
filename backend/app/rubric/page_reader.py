"""Two-reader page reading for scanned / image pages.

Ported from Bihar iTES ``ites-cli/lib/page_reader.py``. A main reader (lightonocr-3-4b) transcribes the page;
an independent second reader (xiaomi-ocr-0) transcribes it again, both with thinking off. Every amount, date,
ID or reference number (any token with 4+ digits) that the second reader (or the page's own typed text) does
not reproduce exactly is marked UNCONF in the text, so nothing downstream builds on a value only one reader
saw. When values disagree, Tesseract (a plain character reader that cannot invent a plausible value) breaks
the tie. Repetition loops and refusals are rejected and read again once. A page where the two readers agree on
almost nothing is marked unclear instead of being guessed.

Added from the tender-extraction POC (``pipeline._read_region_tree``): when a reader's output is cut off
(finish_reason == "length"), the page is read again as two overlapping full-width bands, split once more if a
band is still cut off. A page whose bands stay cut off is a failed read: partial text is never accepted.
"""
from __future__ import annotations

import base64
import concurrent.futures as _cf
import html
import os
import re
import subprocess
import time

import pymupdf as fitz

from ..settings import OCR_CHECK_MODEL, OCR_MAIN_MODEL
from .gateway import Gateway, GatewayError

MAIN_MODEL = OCR_MAIN_MODEL
CHECK_MODEL = OCR_CHECK_MODEL
UNCONF = "⟨?⟩"
UNCLEAR_NOTE = ("[This page is faint or unclear: the two readings of it do not agree. "
                "Values on it are not confirmed - check the page itself.]")
IMAGE_UNCLEAR_NOTE = ("[The picture on this page is not clear: the values read from it are not confirmed. "
                      "The typed text above is exact.]")
FAILED = "[VLM_OCR_FAILED]"
CUT_OFF = "[OCR_CUT_OFF]"
MAX_BAND_DEPTH = 2

CHECK_PROMPT = ("Extract all the text in the image, including headers, footers, letterheads, stamps, seals "
                "and handwritten entries. Copy every number, date and ID exactly as printed.")

_TOK = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_.,:-]*\d[A-Za-z0-9/_.,:-]*")


def _clean(t: str) -> str:
    t = html.unescape(t or "")
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\\[a-zA-Z]+|[{}$|*#`]", " ", t)


def norm_token(v: str) -> str:
    v = v.strip(".,:-/").upper()
    if re.fullmatch(r"[\d,]+(\.\d+)?", v):
        v = v.replace(",", "")
        if "." in v:
            v = v.rstrip("0").rstrip(".")
    return v


def tidy(text: str) -> str:
    """Strip layout markup a reader adds (styles, divs, spans) so the page text is compact; tables are kept."""
    t = text or ""
    t = re.sub(r"(?is)<\s*(div|span|p|center|font)\b[^>]*>|<\s*/\s*(div|span|p|center|font)\s*>", "\n", t)
    t = re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = re.sub(r"<(\w+)\s+[^>]*?(/?)>", r"<\1\2>", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


_DEVA_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def value_tokens(text: str) -> set[str]:
    """Amounts, dates, IDs and reference numbers on a page (tokens with at least 4 digits), normalised."""
    out = set()
    for m in _TOK.finditer(_clean(text).translate(_DEVA_DIGITS)):
        v = norm_token(m.group())
        if sum(c.isdigit() for c in v) >= 4:
            out.add(v)
    return out


def _digits(v: str) -> str:
    return re.sub(r"\D", "", (v or "").translate(_DEVA_DIGITS))


def bad_reading(text: str) -> str:
    """'' if the reading looks usable, else why not (empty, refusal, repetition loop)."""
    s = (text or "").strip()
    if not s or s in (FAILED, CUT_OFF):
        return "empty"
    if re.search(r"\bI (cannot|can't|am unable|'m unable)\b|I am sorry", s[:400]):
        return "refusal"
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if len(lines) > 30 and len(set(lines)) < 0.35 * len(lines):
        return "loop"
    tail = lines[-40:]
    if len(tail) >= 40 and len(set(tail)) <= 3:
        return "loop"
    return ""


def trim_loop(text: str) -> str:
    """Keep the text before a runaway repetition starts."""
    seen: dict[str, int] = {}
    out, rep = [], 0
    for ln in text.splitlines():
        k = ln.strip()
        if k and seen.get(k, 0) >= 3:
            rep += 1
            if rep >= 5:
                break
            continue
        seen[k] = seen.get(k, 0) + 1
        out.append(ln)
    return "\n".join(out)


_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LANGS: set[str] | None = None


def tesseract_langs() -> set[str]:
    """Languages the installed Tesseract has data for (asked once per process)."""
    global _LANGS
    if _LANGS is None:
        try:
            out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=30, text=True).stdout
            _LANGS = {ln.strip() for ln in out.splitlines()[1:] if ln.strip()}
        except Exception:  # noqa: BLE001 - Tesseract missing: tesseract_text returns ""
            _LANGS = set()
    return _LANGS


def tesseract_langs_for(hint_text: str = "") -> list[str]:
    """C8: the Tesseract passes for a page. Always 'eng'; plus 'hin+eng' when the readers' text contains Devanagari
    (Hindi / bilingual pages) and Hindi data is installed. 'eng' stays because the Hindi data misreads Latin digits
    on such pages ('11.12.2026' -> '44.42.2026'), and the tie-break confirms numbers. Plain Tesseract either way."""
    langs = ["eng"]
    if _DEVANAGARI.search(hint_text or "") and "hin" in tesseract_langs():
        langs.append("hin+eng")
    return langs


def tesseract_text(pdf_path: str, page_idx: int, hint_text: str = "", dpi: int = 220) -> str:
    """Plain character reading of the page (no language model, so it never invents a plausible value).
    ``hint_text`` is what the OCR readers read; it only chooses the scripts (see ``tesseract_langs_for``)."""
    try:
        with fitz.open(pdf_path) as doc:
            png = doc[page_idx].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY).tobytes("png")
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        out = []
        for lang in tesseract_langs_for(hint_text):
            p = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "3", "-l", lang], input=png,
                               capture_output=True, timeout=120, env=env)
            out.append(p.stdout.decode("utf-8", "ignore"))
        return "\n".join(t for t in out if t.strip())
    except Exception:  # noqa: BLE001 - Tesseract missing or failed: no tie-break, values stay unconfirmed
        return ""


Clip = tuple[float, float, float, float]  # fractions x0, y0, x1, y1 of the page
FULL: Clip = (0.0, 0.0, 1.0, 1.0)


def render_clip(pdf_path: str, page_idx: int, clip: Clip = FULL, dpi: int = 200, max_side: int = 2048) -> bytes:
    with fitz.open(pdf_path) as doc:
        page = doc[page_idx]
        r = page.rect
        rect = fitz.Rect(r.x0 + clip[0] * r.width, r.y0 + clip[1] * r.height,
                         r.x0 + clip[2] * r.width, r.y0 + clip[3] * r.height)
        zoom = dpi / 72
        if max(rect.width, rect.height) * zoom > max_side:
            zoom = max_side / max(rect.width, rect.height)
        return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect).tobytes("png")


def split_bands(clip: Clip) -> list[Clip]:
    """Two overlapping full-width bands (the POC's ``split_page_region``: halves with 12% overlap)."""
    x0, y0, x1, y1 = clip
    mid, overlap = y0 + (y1 - y0) / 2, (y1 - y0) * 0.12
    return [(x0, y0, x1, mid + overlap), (x0, mid - overlap, x1, y1)]


def _call(gw: Gateway, model: str, img_png: bytes, prompt: str | None, temperature: float,
          purpose: str) -> tuple[str, str | None]:
    img = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(img_png).decode()}}
    content = [img] if not prompt else [img, {"type": "text", "text": prompt}]
    try:
        res = gw.chat(purpose=purpose, model=model, messages=[{"role": "user", "content": content}],
                      max_tokens=gw.config.ocr_max_tokens, temperature=temperature, think=False,
                      top_p=0.9 if temperature > 0 else None)
    except GatewayError:
        return FAILED, None
    return (res.content or "").strip(), res.finish_reason


def _read_region(gw: Gateway, model: str, pdf_path: str, page_idx: int, clip: Clip, prompt: str | None,
                 temperature: float, purpose: str, depth: int = 0) -> str:
    txt, finish = _call(gw, model, render_clip(pdf_path, page_idx, clip), prompt, temperature, purpose)
    if txt == FAILED or finish != "length":
        return txt
    if depth >= MAX_BAND_DEPTH:
        return CUT_OFF
    parts = [_read_region(gw, model, pdf_path, page_idx, band, prompt, temperature, f"{purpose}_band", depth + 1)
             for band in split_bands(clip)]
    if any(p in (FAILED, CUT_OFF) for p in parts):
        return FAILED if FAILED in parts else CUT_OFF
    return "\n".join(parts)


def _read(gw: Gateway, model: str, pdf_path: str, page_idx: int, clip: Clip, prompt: str | None,
          purpose: str) -> tuple[str, str]:
    """Read with one retry: a loop, refusal or empty answer is read again at a higher temperature, then trimmed."""
    txt = _read_region(gw, model, pdf_path, page_idx, clip, prompt, 0.0 if model == CHECK_MODEL else 0.2, purpose)
    why = bad_reading(txt)
    if why in ("loop", "refusal", "empty") and txt not in (FAILED, CUT_OFF):
        again = _read_region(gw, model, pdf_path, page_idx, clip, prompt, 0.5, f"{purpose}_retry")
        if not bad_reading(again):
            return again, ""
        if why == "loop":
            return trim_loop(txt), "loop-trimmed"
    return txt, why


def mark_unconfirmed(main: str, confirmed: set[str]) -> tuple[str, list[str]]:
    """Append UNCONF after every value token in `main` that is not in `confirmed`."""
    flagged: list[str] = []
    conf_digits = {_digits(c) for c in confirmed if len(_digits(c)) >= 4}

    def sub(m: re.Match) -> str:
        raw = m.group()
        v = norm_token(raw)
        if sum(c.isdigit() for c in v) < 4:
            return raw
        if v in confirmed or _digits(v) in conf_digits:  # 1,39,000 vs 139000; 05-06-2025 vs 05.06.2025
            return raw
        flagged.append(v)
        core = raw.rstrip(".,:-/")
        return core + UNCONF + raw[len(core):]

    return _TOK.sub(sub, main), flagged


def combine(main: str, check: str, typed: str = "") -> dict:
    """Combine the two readings (plus any typed text on the page) into the page text the extraction sees."""
    m_bad, c_bad = bad_reading(main), bad_reading(check)
    if m_bad in ("empty", "refusal") and c_bad in ("empty", "refusal"):
        return {"text": typed.strip(), "method": "read_failed" if not typed.strip() else "digital",
                "unconfirmed": [], "clarity": 0.0}
    if m_bad in ("empty", "refusal"):  # main reader failed: the check reading is used, every value unconfirmed
        main, check = check, ""
    main = tidy(main)
    mt, ct, tt = value_tokens(main), value_tokens(check), value_tokens(typed)
    agree = mt & (ct | tt)
    agree_digits = {_digits(x) for x in (ct | tt) if len(_digits(x)) >= 4}
    agree |= {x for x in mt if _digits(x) in agree_digits}
    clarity = len(agree) / len(mt) if mt else 1.0
    marked, flagged = mark_unconfirmed(main, agree)
    unclear = len(mt) >= 5 and clarity < 0.3
    typed_page = len((typed or "").strip()) >= 40
    if unclear and typed_page:
        body, method = IMAGE_UNCLEAR_NOTE + "\n" + marked, "read2"
    elif unclear:
        body, method = UNCLEAR_NOTE + "\n" + marked, "unclear"
    else:
        body, method = marked, "read2"
    return {"text": body, "method": method, "unconfirmed": sorted(set(flagged)), "clarity": round(clarity, 3)}


def _timed_read(*args) -> tuple[str, float]:
    t0 = time.perf_counter()
    text = _read(*args)[0]
    return text, round(time.perf_counter() - t0, 3)


def _both(gw: Gateway, pdf_path: str, page_idx: int, clip: Clip, timings: dict | None = None) -> tuple[str, str]:
    with _cf.ThreadPoolExecutor(2) as ex:  # both readers at once
        fm = ex.submit(_timed_read, gw, MAIN_MODEL, pdf_path, page_idx, clip, None, "ocr_main")
        fc = ex.submit(_timed_read, gw, CHECK_MODEL, pdf_path, page_idx, clip, CHECK_PROMPT, "ocr_check")
        (main, tm), (check, tc) = fm.result(), fc.result()
    if timings is not None:
        timings["main_reader"] = round(timings.get("main_reader", 0.0) + tm, 3)
        timings["check_reader"] = round(timings.get("check_reader", 0.0) + tc, 3)
    return main, check


def read_page(pdf_path: str, page_idx: int, typed_text: str, gw: Gateway,
              tesseract=tesseract_text) -> dict:
    """Read one page image with both readers. page_idx is 0-based. Returns
    {text, method, unconfirmed, clarity, tesseract_used, notes}; text already has UNCONF marks."""
    timings: dict[str, float] = {}
    main, check = _both(gw, pdf_path, page_idx, FULL, timings)
    if main in (FAILED, CUT_OFF) or check in (FAILED, CUT_OFF):
        # a reader was unreachable or stayed cut off: never save a half reading; the page is read again next run
        why = "cut off even in bands" if CUT_OFF in (main, check) else "reader unavailable"
        return {"text": typed_text.strip(), "method": "read_failed", "unconfirmed": [], "clarity": 0.0,
                "notes": [f"image reading failed ({why})"], "timings": timings}
    res = combine(main, check, typed_text)
    res["tesseract_used"] = False
    if res.get("unconfirmed"):  # a third, plain reader settles values the two readers disagree on
        t0 = time.perf_counter()
        tess = tesseract(pdf_path, page_idx, f"{main}\n{check}")
        timings["tesseract"] = round(time.perf_counter() - t0, 3)
        if tess:
            res = combine(main, check + "\n" + tess, typed_text)
            res["tesseract_used"] = True
    res["notes"] = []
    if res["method"] == "unclear":
        res["notes"].append("page unclear: the two readings do not agree")
    if PLACEHOLDER.search(main or ""):
        t0 = time.perf_counter()
        add_picture_text(res, pdf_path, page_idx, gw)
        timings["pictures"] = round(time.perf_counter() - t0, 3)
    res["timings"] = timings
    return res


PLACEHOLDER = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b", re.I)
PICTURE_HEAD = "[Text in the picture on this page]"
PICTURE_ONE_READER = "[Text in a picture on this page, read by one reader only: not confirmed]"
MAX_PICTURES = 3
PICTURE_UNREAD = "[A picture on this page could not be read: its text is missing here]"


def figure_boxes(pdf_path: str, page_idx: int, lo: float = 0.06, hi: float | None = None, limit: int = 3) -> list[Clip]:
    """Embedded pictures big enough to carry content (certificates, receipts, stamps), not logos and not a full-page scan."""
    out: list[tuple[float, Clip]] = []
    with fitz.open(pdf_path) as doc:
        page = doc[page_idx]
        r = page.rect
        if hi is None:
            hi = 0.97 if len(page.get_text("text").strip()) >= 40 else 0.85
        area = max(r.width * r.height, 1.0)
        for info in page.get_image_info(xrefs=False):
            b = info.get("bbox")
            if not b:
                continue
            x0, y0, x1, y1 = max(b[0], r.x0), max(b[1], r.y0), min(b[2], r.x1), min(b[3], r.y1)
            a = max(0.0, x1 - x0) * max(0.0, y1 - y0) / area
            if lo <= a <= hi:
                box = ((x0 - r.x0) / r.width, (y0 - r.y0) / r.height, (x1 - r.x0) / r.width, (y1 - r.y0) / r.height)
                if not any(abs(box[0] - o[1][0]) < 0.02 and abs(box[1] - o[1][1]) < 0.02 for o in out):
                    out.append((a, box))
    return [b for _, b in sorted(out, reverse=True)[:limit]]


def add_picture_text(res: dict, pdf_path: str, page_idx: int, gw: Gateway) -> dict:
    """The main reader leaves embedded pictures as placeholders: read each real picture with both readers, the largest MAX_PICTURES of a
    page. Nothing is dropped silently: a picture a reader failed on (or both refused) is named in the text and counted in
    ``pictures_failed``, and the page is not cached (read again next run); what the other reader read stands there with every value
    unconfirmed. Pictures beyond the limit are counted in ``pictures_skipped``. Two empty readings are a photo or a seal: no text."""
    boxes = figure_boxes(pdf_path, page_idx, limit=50)

    def note(words: str) -> None:
        res["notes"] = [*(res.get("notes") or []), words]

    for box in boxes[:MAX_PICTURES]:
        main, check = _both(gw, pdf_path, page_idx, box)
        failed = [x in (FAILED, CUT_OFF) for x in (main, check)]
        refused = [not f and bad_reading(x) == "refusal" for f, x in zip(failed, (main, check))]
        nothing = any(refused) and all(f or bad_reading(x) in ("empty", "refusal") for f, x in zip(failed, (main, check)))
        if any(failed) or nothing:
            why = "both readers refused it" if all(refused) else "one reader refused it, the other found no text" if nothing and not any(failed) else "cut off even in bands" if CUT_OFF in (main, check) else "reader unavailable"
            res["pictures_failed"] = res.get("pictures_failed", 0) + 1
            other = "" if all(failed) or nothing else check if failed[0] else main
            if other and not bad_reading(other):
                c = combine(other, "")
                res["text"] = f"{res['text']}\n\n{PICTURE_ONE_READER}\n{c['text']}"
                res["unconfirmed"] = sorted(set(res.get("unconfirmed", [])) | set(c.get("unconfirmed", [])))
                note(f"a picture on this page was read by one reader only ({why}); its text is not confirmed")
            else:
                res["text"] = f"{res['text']}\n\n{PICTURE_UNREAD}"
                note(f"a picture on this page was not read ({why}); its text is missing")
            continue
        c = combine(main, check)
        if c.get("method") == "read_failed" or not (c.get("text") or "").strip():
            continue
        res["text"] = f"{res['text']}\n\n{PICTURE_HEAD}\n{c['text']}"
        res["unconfirmed"] = sorted(set(res.get("unconfirmed", [])) | set(c.get("unconfirmed", [])))
        res["pictures_read"] = res.get("pictures_read", 0) + 1
    left = len(boxes) - MAX_PICTURES
    if left > 0:
        res["pictures_skipped"] = left
        res["text"] = f"{res['text']}\n\n[{left} more picture(s) on this page were not read]"
        note(f"{left} more picture(s) on this page were not read (at most {MAX_PICTURES} a page are)")
    return res


def unconfirmed_values(text: str) -> list[str]:
    """Values marked as not confirmed in a page text."""
    return [m.group(1) for m in re.finditer(r"([A-Za-z0-9/_.,:-]+)" + re.escape(UNCONF), text or "")]


def strip_unconf(text: str) -> str:
    return (text or "").replace(UNCONF, "")

