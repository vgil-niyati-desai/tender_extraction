"""Mechanical check of an answer key: every quote must appear on its cited page; technical marks must add up.

Typed PDF pages are checked in three readings (layout, reading order, PyMuPDF); HTML/TXT files by tag-stripped text.
Scanned quotes (scanned: true) cannot be checked by text and are counted separately.
Usage: python -I keycheck.py keys/<t>.json [...]
"""
import html
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score_v2 as s  # noqa: E402

HERE = Path(__file__).resolve().parent
SOURCES = Path(os.environ.get("BENCH_SOURCES", HERE / "sources"))  # tender files (gitignored)


def html_text(p: Path) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", p.read_text(errors="replace")))
    return re.sub(r"\s+", " ", t)


def quotes(key):
    def walk(o, path):
        if isinstance(o, dict):
            q = o.get("quote") or o.get("quote_after")
            f = o.get("file") or o.get("source_file")
            pg = o.get("pages") or o.get("page")
            if q and f and pg:
                yield path, f, s.pages_of(pg), q, bool(o.get("scanned"))
            for k, v in o.items():
                if k not in ("quote", "quote_after"):
                    yield from walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from walk(v, f"{path}[{i}]")
    yield from walk(key, "")


def check(kpath: Path):
    key = json.loads(kpath.read_text())
    src = SOURCES / key["tender_id"]
    ok = bad = scanned = 0
    fails = []
    for path, f, pages, q, sc in quotes(key):
        fp = src / f
        if sc:
            scanned += 1
            continue
        if fp.suffix.lower() in (".html", ".htm", ".txt") and fp.exists():
            hit = s.norm(q) in s.norm(html_text(fp) if fp.suffix.lower() != ".txt" else fp.read_text())
        else:
            hit = s.quote_on_pages(str(src), f, pages, q)
        if hit is None:
            scanned += 1  # page has no text layer
        elif hit:
            ok += 1
        else:
            bad += 1
            fails.append(f"{path} {f} p{sorted(pages)}: {q[:90]!r}")
    em = key.get("evaluation_method") or {}
    tq = key.get("tq_criteria") or []
    total = sum(s.num(t.get("max_marks")) or 0 for t in tq)
    sums = "n/a" if not tq else ("ok" if s.num_eq(total, em.get("total_technical_marks")) else f"MISMATCH {total} vs {em.get('total_technical_marks')}")
    print(f"{key['tender_id']}: quotes ok {ok}, failed {bad}, scanned/unchecked {scanned}; TQ sum {sums}; PQ {len(key.get('pq_criteria') or [])} TQ {len(tq)} amend {len(key.get('amendments') or [])}")
    for x in fails:
        print("   FAIL", x)


if __name__ == "__main__":
    for a in sys.argv[1:]:
        check(Path(a))
