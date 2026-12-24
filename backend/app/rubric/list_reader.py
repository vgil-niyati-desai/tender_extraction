"""Long lists out of a tender, for blocks beside the eligibility and technical rows: function lists, staff tables, contract clauses, price forms.

``read_rows`` puts pages into chunks that fit one call, asks up to four at a time (the harvest's own call), asks a chunk that failed again in
halves, and keeps a row only when its words stand on a page: text, file and page are always the page's own, never the model's. A page nobody got
an answer for is named in ``not_read``.

``add_blocks`` is the one extra step after the frozen pipeline. It adds top-level blocks to the finished rubric and never changes a field that is
there already. A category adds its reader to ``READERS``: ``reader(pages, amendments, gateway, cfg) -> Reading``.
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import logging
import re
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..settings import Settings
from .evidence import snap_quote
from .extract import page_block
from .gateway import Gateway
from .harvest import _call
from .validate import Page, Sources

logger = logging.getLogger(__name__)
CHUNK_CHARS = 9000  # a dense table comes back about as long as it went in, plus the JSON around it
MAX_TOKENS = 8000
SHARED_LINES = 4
FOUND, NONE, SEPARATE_FILE, FAILED = "found", "none", "separate_file", "failed"
BLOCKS = ("staff_requirements", "functional_requirements", "commercial_terms", "price_schedule", "price_rules", "conflicts")
READERS: dict[str, Callable[..., "Reading"]] = {}


@dataclass
class Reading:
    rows: Any = field(default_factory=list)
    not_read: list[dict[str, Any]] = field(default_factory=list)  # pages without an answer
    dropped: int = 0  # rows whose words stand on no page of their chunk
    state: str | None = None  # None: found or none, by the rows
    info: dict[str, Any] = field(default_factory=dict)  # what the category wants to say about the block (answer scheme, missing numbers ...)


def _unreadable(p: dict) -> bool:
    return p.get("method") == "read_failed" or (p.get("method") not in (None, "digital") and not str(p.get("text") or "").strip())


def chunks(pages: list[dict], size: int = CHUNK_CHARS) -> list[list[dict]]:
    """Pages of one file, in order, up to ``size`` characters. The last page of a chunk opens the next one too: a row may run over the page
    break, and the heading above it may stand there."""
    out: list[list[dict]] = []
    for p in pages:
        last = out[-1] if out else None
        if last and last[-1].get("file") == p.get("file"):
            if sum(len(x["text"]) for x in last) + len(p["text"]) <= size:
                last.append(p)
                continue
            if len(last[-1]["text"]) + len(p["text"]) <= size:
                out.append([last[-1], p])
                continue
        out.append([p])
    return out


def _pattern(text: str) -> re.Pattern | None:
    """The words in order, over line breaks and words broken with a hyphen; never a part of a longer word ('KYC' is not in 'CKYC')."""
    words = text.split()
    if not words:
        return None
    body = r"\s+".join(r"(?:-[ \t]*\n[ \t]*)?".join(re.escape(ch) for ch in w) for w in words)
    return re.compile((r"(?<!\w)" if words[0][0].isalnum() else "") + body + (r"(?!\w)" if words[-1][-1].isalnum() else ""), re.I)


def _flat(text: str) -> str:
    return " ".join(re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=[a-z])", "", text).split())


def _claimed(row: dict) -> int | None:
    m = re.search(r"\d+", str(row.get("page") or ""))
    return int(m.group()) if m else None


def _place(row: dict, text: str, pages: list[Page]) -> tuple[Page, int, str, int] | None:
    """(page, where on it, the page's own words, how often they stand there). The page the model names comes first."""
    rx = _pattern(text)
    for pg in sorted(pages, key=lambda p: p.page != _claimed(row)):
        if rx and (hits := list(rx.finditer(pg.text))):
            return pg, hits[0].start(), _flat(hits[0].group()), len(hits)
    got = snap_quote(text, pages)  # a longer text with a typing error, or one that runs over the page break
    if not got:
        return None
    first = got["spans"][0]
    pg = next(p for p in pages if (p.file, p.page) == (first["file"], first["page"]))
    return pg, max(pg.text.find(first["text"]), 0), _flat(" ".join(s["text"] for s in got["spans"])), 1


def _ask(chunk: list[dict], ask: Callable[[str], dict | None]) -> tuple[list[tuple[dict, list[dict]]], list[dict]]:
    """([(row, the pages it was read from)], pages without an answer). A call that fails or runs out of room is asked again in halves."""
    ans = ask("".join(page_block(p) for p in chunk))
    rows = (ans or {}).get("rows")
    if isinstance(rows, list):
        return [(r, chunk) for r in rows if isinstance(r, dict)], []
    if len(chunk) > 1:
        half = len(chunk) // 2
        parts = [chunk[:half], chunk[half:]]
    else:
        page, lines = chunk[0], chunk[0]["text"].split("\n")
        half = len(lines) // 2
        if half <= 2 * SHARED_LINES or page.get("_cuts", 0) >= 2:
            return [], [page]
        # cut at a line end, some lines in both halves: a row at the cut is whole in one of them
        parts = [[{**page, "text": "\n".join(t), "_cuts": page.get("_cuts", 0) + 1}] for t in (lines[:half + SHARED_LINES], lines[half - SHARED_LINES:])]
    got = [_ask(part, ask) for part in parts]
    return [r for rows_, _ in got for r in rows_], [p for _, missed in got for p in missed]


def read_rows(pages: list[dict], gw: Gateway, cfg: Settings, *, purpose: str, system: str, fields: tuple[str, ...], size: int = CHUNK_CHARS) -> Reading:
    """Every row the pages state, in the order of the pages. ``system`` must ask for JSON {"rows": [{"text": words copied from the page, "page": n,
    ...}]}; of the rest only ``fields`` are kept. Each row gets ``text``, ``file`` and ``page``."""
    index = {(p.get("file"), p.get("page")): n for n, p in enumerate(pages)}
    source = {(p.file, p.page): p for p in Sources(pages, []).base}
    out = Reading(not_read=[{"file": p.get("file"), "page": p.get("page")} for p in pages if _unreadable(p)])
    parts = chunks([p for p in pages if str(p.get("text") or "").strip()], size)
    with cf.ThreadPoolExecutor(4) as ex:
        answers = list(ex.map(lambda c: _ask(c, lambda text: _call(gw, cfg, purpose, system, text, MAX_TOKENS)), parts))
    used: Counter = Counter()
    placed: dict[tuple[int, int, int], dict] = {}
    for rows, missed in answers:
        out.not_read += [{"file": p["file"], "page": p["page"]} for p in missed]
        for row, chunk in rows:
            text = str(row.get("text") or "")
            got = _place(row, text, list({(p["file"], p["page"]): source[(p["file"], p["page"])] for p in chunk}.values())) if text.strip() else None
            if got is None:
                out.dropped += 1
                continue
            page, at, words, times = got
            key = (page.file, page.page, words.lower())
            if used[key] >= times:  # read twice (the page two chunks share), or a model repeating itself: once per time it is printed
                continue
            spot = (index[(page.file, page.page)], at, used[key])
            used[key] += 1
            kept = placed.get(spot)
            if kept is None or len(words) > len(kept["text"]):  # the same place read half and whole
                placed[spot] = {**{f: row.get(f) for f in fields}, "text": words, "file": page.file, "page": page.page}
    out.rows = [placed[k] for k in sorted(placed)]
    out.not_read = list({(x["file"], x["page"]): x for x in out.not_read}.values())
    return out


def amended(row: dict, new: dict) -> dict:
    """The row as a later amendment states it; the first text and its place stay in sight."""
    return {**row, **new, "requirement_before": row.get("requirement_before") or row.get("requirement") or row.get("text"),
            "source_before": row.get("source_before") or {"file": row.get("file"), "page": row.get("page")}, "amended_by": new.get("file")}


def add_blocks(rubric: dict, pages: list[dict], amendments: list[tuple[str, list[dict]]], gateway: Callable[[], Gateway], cfg: Settings,
               readers: dict[str, Callable[..., Reading]] | None = None) -> None:
    """Runs each reader on its own copy of the pages. One that fails leaves the tender and the other blocks as they are and says so in
    ``block_status``. Without readers nothing is written at all."""
    for name, reader in (READERS if readers is None else readers).items():
        if name not in BLOCKS:
            raise ValueError(f"{name} is not a block of the rubric")
        try:
            got = reader(copy.deepcopy(pages), copy.deepcopy(amendments), gateway(), cfg)
            state = got.state or (FOUND if got.rows else NONE)
            status = {**got.info, "state": state, "not_read": got.not_read, "dropped": got.dropped}
            rubric[name] = got.rows
        except Exception as error:  # noqa: BLE001 - an extra block never costs the tender its rubric
            last = traceback.extract_tb(error.__traceback__)[-1]
            logger.error("Block %s could not be read: %s at %s:%s", name, type(error).__name__, Path(last.filename).name, last.lineno)
            status = {"state": FAILED, "not_read": [], "dropped": 0}
        rubric.setdefault("block_status", {})[name] = status
