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
from .harvest import _call, _pieces
from .validate import Page, Sources

logger = logging.getLogger(__name__)
CHUNK_CHARS = 9000  # a dense table comes back about as long as it went in, plus the JSON around it
MAX_TOKENS = 8000
SHARED_LINES = 4
MAX_CUTS = 6  # a page of up to about 64 x SMALL characters still gets through
SMALL = 1500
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


def _length(page: dict) -> int:
    return len(page["text"])


def chunks(pages: list[dict], size: int = CHUNK_CHARS, cost: Callable[[dict], int] = _length) -> list[list[dict]]:
    """Pages of one file, in order, up to ``size`` characters. The last page of a chunk opens the next one too: a row may run over the page
    break, and the heading above it may stand there. ``cost``: what a page counts for, by default its characters."""
    out: list[list[dict]] = []
    for p in pages:
        last = out[-1] if out else None
        if last and last[-1].get("file") == p.get("file"):
            if sum(map(cost, last)) + cost(p) <= size:
                last.append(p)
                continue
            if cost(last[-1]) + cost(p) <= size:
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


def _fills_line(text: str, a: int, b: int) -> bool:
    before, after = text[text.rfind("\n", 0, a) + 1:a], text[b:].split("\n", 1)[0]
    return not re.search(r"[A-Za-z]{2}", before) and not re.search(r"\w", after)


def _claimed(row: dict) -> int | None:
    m = re.search(r"\d+", str(row.get("page") or ""))
    return int(m.group()) if m else None


def _place(row: dict, text: str, pages: list[Page]) -> tuple[Page, int, str, int] | None:
    """(page, where on it, the page's own words, how often they stand there). The page the model names comes first."""
    rx = _pattern(text)
    for pg in sorted(pages, key=lambda p: p.page != _claimed(row)):
        if rx and (hits := list(rx.finditer(pg.text))):
            own = next((m for m in hits if _fills_line(pg.text, *m.span())), hits[0])  # 'RTGS' on its own line, not the start of 'RTGS Reports'
            return pg, own.start(), _flat(own.group()), len(hits)
    got = snap_quote(text, pages)  # a longer text with a typing error, or one that runs over the page break
    if not got:
        return None
    first = got["spans"][0]
    pg = next(p for p in pages if (p.file, p.page) == (first["file"], first["page"]))
    return pg, max(pg.text.find(first["text"]), 0), _flat(" ".join(s["text"] for s in got["spans"])), 1


def _ask(chunk: list[dict], ask: Callable[[str], dict | None], too_long: Callable[[list[dict]], bool] = lambda _c: False) -> tuple[list[tuple[dict, list[dict]]], list[dict]]:
    """([(row, the pages it was read from)], pages without an answer). A call that fails or runs out of room is asked again in halves; one
    that is ``too_long`` for one answer from the start is not asked whole at all."""
    whole = too_long(chunk) and (len(chunk) > 1 or chunk[0].get("_cuts", 0) < MAX_CUTS)
    ans = None if whole else ask("".join(page_block(p) for p in chunk))
    rows = (ans or {}).get("rows")
    if isinstance(rows, list):
        return [(r if isinstance(r, dict) else {}, chunk) for r in rows], []  # a row that is no object has no words: counted as dropped
    if len(chunk) > 1:
        half = len(chunk) // 2
        parts = [chunk[:half], chunk[half:]]
    else:
        page, lines = chunk[0], chunk[0]["text"].split("\n")
        half, cuts = len(lines) // 2, page.get("_cuts", 0)
        if cuts >= MAX_CUTS or (not whole and cuts >= 2 and len(page["text"]) <= SMALL):  # a part this small does not fail for its length
            return [], [page]
        if half > 2 * SHARED_LINES:  # cut at a line end, some lines in both halves: a row at the cut is whole in one of them
            texts = ["\n".join(lines[:half + SHARED_LINES]), "\n".join(lines[half - SHARED_LINES:])]
        elif len(page["text"]) > SMALL:  # a table read into a few very long lines
            texts = _pieces(page["text"], len(page["text"]) // 2 + 1)
        else:
            return _ask(chunk, ask) if whole else ([], [page])  # cannot be cut: asked as it is
        parts = [[{**page, "text": t, "_cuts": cuts + 1}] for t in texts if t.strip()]
    got = [_ask(part, ask, too_long) for part in parts]
    return [r for rows_, _ in got for r in rows_], [p for _, missed in got for p in missed]


def read_rows(pages: list[dict], gw: Gateway, cfg: Settings, *, purpose: str, system: str, fields: tuple[str, ...], size: int = CHUNK_CHARS,
              distinct: Callable[[dict], tuple] = lambda row: (), cost: Callable[[dict], int] = _length, max_tokens: int = MAX_TOKENS) -> Reading:
    """Every row the pages state, in the order of the pages. ``system`` must ask for JSON {"rows": [{"text": words copied from the page, "page": n,
    ...}]}; of the rest only ``fields`` are kept. Each row gets ``text``, ``file`` and ``page``. The same words are one row, unless ``distinct`` tells two rows
    apart: one sentence may state two rules.
    ``cost`` and ``size``: how much of an answer a page needs, and how much one answer holds; a page above it is cut before it is asked."""
    index = {(p.get("file"), p.get("page")): n for n, p in enumerate(pages)}
    source = {(p.file, p.page): p for p in Sources(pages, []).base}
    out = Reading(not_read=[{"file": p.get("file"), "page": p.get("page")} for p in pages if _unreadable(p)])
    parts = chunks([p for p in pages if str(p.get("text") or "").strip()], size, cost)
    split = cost is not _length
    with cf.ThreadPoolExecutor(4) as ex:
        answers = list(ex.map(lambda c: _ask(c, lambda text: _call(gw, cfg, purpose, system, text, max_tokens),
                                               (lambda part: sum(map(cost, part)) > size) if split else (lambda _part: False)), parts))
    used: Counter = Counter()
    placed: dict[tuple, dict] = {}
    for rows, missed in answers:
        out.not_read += [{"file": p["file"], "page": p["page"]} for p in missed]
        here: Counter = Counter()  # in this chunk alone: a page two chunks share is seen whole by both, so the fuller of the two counts, never the sum
        for row, chunk in rows:
            text = str(row.get("text") or "")
            got = _place(row, text, list({(p["file"], p["page"]): source[(p["file"], p["page"])] for p in chunk}.values())) if text.strip() else None
            if got is None:
                out.dropped += 1
                continue
            page, at, words, times = got
            mark = tuple(str(v if v is not None else "").strip().lower() for v in distinct(row))
            key = (page.file, page.page, words.lower(), mark)
            here[key] += 1
            if used[key] >= times or here[key] <= used[key]:  # read twice (the page two chunks share), or a model repeating itself: once per time it is printed
                continue
            spot = (index[(page.file, page.page)], at, used[key], mark)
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
