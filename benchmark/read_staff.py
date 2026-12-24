"""What the tenders ask about people, read on the development tenders and held against the staff key, in one command.

    python benchmark/read_staff.py --out DIR --dry-run         no request: pages, calls, and whether every row of the key stands on a page that is asked
    python benchmark/read_staff.py --out DIR --gpu-released    the real run, only after the coordinator has released the GPU

At most 3 requests are open at once. Saved pages are used, or the text layer of a typed PDF; no OCR. A tender that is done with this code is not asked
again. The key's tenders were used to build this, so the figures say how the reading does on known tenders, nothing about new ones.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.rubric import list_reader, staff_rows  # noqa: E402
from backend.app.rubric.gateway import CallResult, Gateway  # noqa: E402
from backend.app.settings import settings  # noqa: E402

BAKEOFF, WORK = Path.home() / "apps" / "tender-extraction-bakeoff", Path.home() / "work" / "train_pool"
KEY = BAKEOFF / "issue_board" / "categories" / "staff_dev_key.json"
FOLDERS = (*(BAKEOFF / "train_pool" / f"batch{n}" for n in (1, 2, 3)), BAKEOFF / "profile_test", WORK / "setB", WORK / "setC")  # development tenders only


class Dry:
    calls = 0

    def chat(self, **_):
        Dry.calls += 1
        return CallResult('{"rows": []}', "", "stop", {})


def load(folder: Path) -> tuple[list[dict], list[tuple[str, list[dict]]]] | None:
    """(pages of the tender, its amendments) from a saved run, else from its typed PDFs."""
    saved = next((folder / d / "pages.json" for d in ("system", "extract") if (folder / d / "pages.json").is_file()), None)
    if saved:
        pages = json.loads(saved.read_text(encoding="utf-8"))
    else:
        import pymupdf
        pages = [{"file": f.name, "page": n, "text": p.get_text(), "method": "digital", "role": "rfp"} for f in sorted((folder / "source").glob("*.pdf")) for n, p in enumerate(pymupdf.open(f), 1)]
    amendments: dict[str, list[dict]] = {}
    for p in pages:
        if p.get("role") == "amendment":
            amendments.setdefault(p["file"], []).append(p)
    return ([p for p in pages if p.get("role") != "amendment"], list(amendments.items())) if pages else None


def words(text: object) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def same(key: dict, row: dict) -> bool:
    if key["page"] != row["page"] or key["file"] != row["file"]:
        return False
    asked = words((key["personnel"] or [{}])[0].get("role"))
    if key["kind"] == "role":
        return bool(asked) and len(asked & words(row["title"])) >= 0.6 * len(asked)
    quote = words(key["quote"])
    return len(quote & words(row["requirement"])) >= 0.6 * len(quote)


KIND = {"headcount": {"headcount"}, "certified_people": {"certified", "headcount"}, "role": {"role"}, "team_no_rule": {"team", "role"}, "cv_format": {"cv_format", "team"}}


def score(key: list[dict], rows: list[dict]) -> tuple[Counter, list[str]]:
    c, wrong, used = Counter(), [], set()
    for k in key:
        c["asked"] += 1
        hit = next((n for n, r in enumerate(rows) if n not in used and same(k, r)), None)
        if hit is None:
            wrong.append(f"MISSED {k['id']} p.{k['page']} {k['kind']}: {k['quote'][:80]}")
            continue
        used.add(hit)
        r = rows[hit]
        c["found"] += 1
        c["kind right"] += r["staff_kind"] in KIND[k["kind"]]
        c["stage right"] += r["stage"] == k["stage"]
        if r["stage"] != k["stage"]:
            wrong.append(f"STAGE {k['id']}: {r['stage']} for {k['stage']}")
        want, got = (k["personnel"] or [{}])[0], (r["personnel"] or [{}])[0]
        for name in ("count", "experience_years") if k["kind"] in ("headcount", "certified_people", "role") else ():
            if want.get(name) not in (None, 1):
                c["numbers"] += 1
                if got.get(name) == want[name] or got.get(name) == want[name] - 1:  # 'more than 100' is 101 in the key
                    c["numbers right"] += 1
                else:
                    wrong.append(f"NUMBER {k['id']} {name}: {got.get(name)} for {want[name]}")
    c["rows not in the key"] = sum(1 for n, r in enumerate(rows) if n not in used and r["stage"] in ("bid", "scoring"))
    return c, wrong


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", default="")
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument("--dry-run", action="store_true")
    how.add_argument("--gpu-released", action="store_true")
    a = ap.parse_args(argv)
    cfg = replace(settings, rubric_max_inflight=min(settings.rubric_max_inflight, 3))  # RUBRIC_MAX_INFLIGHT lowers it
    key: dict[str, list[dict]] = {}
    for r in json.loads(KEY.read_text(encoding="utf-8"))["rows"]:
        key.setdefault(r["tender"], []).append(r)
    code = hashlib.sha256(b"".join(Path(m.__file__).read_bytes() for m in (staff_rows, list_reader))).hexdigest()[:16]
    total, failed = Counter(), 0
    a.out.mkdir(parents=True, exist_ok=True)
    for folder in sorted((d for f in FOLDERS if f.is_dir() for d in f.iterdir() if d.is_dir() and not d.name.startswith("_") and a.only in d.name), key=lambda d: d.name):
        got = load(folder) if (folder / "source").is_dir() else None
        if not got:
            continue
        pages, amendments = got
        if a.dry_run:
            before = Dry.calls
            seen = staff_rows.read(pages, amendments, Dry(), cfg).info["counts"]
            on = {(p["file"], p["page"]) for p in [*pages, *(x for _, y in amendments for x in y)] if staff_rows.asks_about_people(p)}
            lost = [k["id"] for k in key.get(folder.name, []) if (k["file"], k["page"]) not in on]
            print(f"{folder.name}: {seen['asked']} of {seen['pages']} pages, {Dry.calls - before} calls" + (f"; NOT ASKED: {lost}" if lost else ""))
            total.update(pages=seen["pages"], asked=seen["asked"], calls=Dry.calls - before, lost=len(lost))
            continue
        out = a.out / f"{folder.name}.json"
        old = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        if old.get("code") != code or old.get("gaps"):
            rubric: dict = {"tq_criteria": []}
            with Gateway(cfg) as gw:
                gaps = staff_rows.add(rubric, pages, amendments, lambda gw=gw: gw, cfg)
                asked, answered = ({str(c.get(k) or c.get("model")) for c in gw.calls} for k in ("model", "response_model"))
            old = {"code": code, "gaps": gaps, "rows": rubric.get(staff_rows.BLOCK) or [], "status": rubric["block_status"], "models": sorted(asked | answered)}
            out.write_text(json.dumps(old, indent=1, ensure_ascii=False), encoding="utf-8")
        failed += bool(old["gaps"])
        c, wrong = score(key.get(folder.name, []), old["rows"])
        total.update(c)
        print(f"\n{folder.name}: {dict(c)} models {old['models']}" + "".join(f"\n  GAP {g}" for g in old["gaps"]) + "".join(f"\n  {w}" for w in wrong), flush=True)
    print("\nALL", dict(total), f"tenders with gaps: {failed}")
    return 2 if failed or total["lost"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
