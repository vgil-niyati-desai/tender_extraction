"""PMS snapshot (read-only, taken once) and ``SnapshotPMS``, a drop-in for ``ReadOnlyPMS`` that NEVER calls PMS.

Take (or resume) the snapshot; every request is a GET through ``ReadOnlyPMS`` (read commands only), at most one
request a second, and is cached on disk, so a stopped run resumes where it stopped::

    python -m backend.app.qualify.snapshot take [--dir DIR]
    python -m backend.app.qualify.snapshot status [--dir DIR]
    python -m backend.app.qualify.snapshot search "core banking" [--limit 10]     # local stand-in for PMS search

What is stored (``DIR``, default ``~/apps/tender-extraction-bakeoff/evidence_index/snapshot``; files mode 600):

* ``responses/<command>__<hash>.json``: raw PMS answers, named exactly like ``ReadOnlyPMS`` cache files (overview,
  ``projects limit=500``, ``project id=`` for every project, ``company full=1``, ``staff_stats``, the broad
  ``search`` listing queries, and the full ``doc`` reads);
* ``docs/<doc id>.json``: every page of every project document, company document and unlinked past-work document
  (``document`` metadata, ``pages_available``, ``pages``);
* ``manifest.json``: when, how many requests, coverage, the PMS version listing (project ids, document ids,
  ``created_at``, ``version_no``, ``supersedes_id``) and the unlinked-document listing;
* ``run_cache_index.json``: file name -> path of earlier runs' ``pms_cache`` answers (replayed on a miss; the sealed
  hold-out folders are never opened).

``SnapshotPMS(snapshot_dir).get(command, **args)`` answers from the snapshot: ``doc`` reads are cut to the asked
``pages`` / ``max_chars`` exactly as PMS cuts them; other commands must match a stored answer (same command and
arguments) or an earlier run's cached answer. ``search`` that matches neither is answered by a LOCAL text search
over the snapshot pages (labelled ``"_source": "snapshot_local_search"``; not PMS's ranking, and only over the
snapshot's documents) unless ``search_fallback=False``. Anything else raises ``SnapshotMiss``.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from .context import EXCLUDED_TYPES
from .pms_client import PMSError, ReadOnlyPMS, check_read

BAKEOFF = Path.home() / "apps" / "tender-extraction-bakeoff"
SNAPSHOT_DIR = BAKEOFF / "evidence_index" / "snapshot"
# never opened, never walked into
FORBIDDEN = (BAKEOFF / "holdout_sealed", BAKEOFF / "profile_test" / "tq_unseen")
# common words: the union of their search hits lists every document with readable text (PMS caps a search at 1000)
BROAD_QUERIES = ["the", "of", "and", "to", "in", "for", "a", "is", "by", "date", "no", "1", "2", "0", "with", "name"]
FULL_CHARS = 2_000_000
CUT = "[cut: ask for this page with pages=]"
NOT_PROOF_TYPES = set(EXCLUDED_TYPES) | {"Tender Notice", "Cover / Tender Notice", "Supporting Form",
                                         "Educational Certificate", "Certification", "Honorary Certificate"}
PAST_WORK_TYPES = {"Completion Certificate", "Client Testimonial", "Go-live Certificate", "Work Order", "Contract",
                   "Agreement", "LOI", "Purchase Order", "Acceptance of Tender-cum-Order",
                   "Acceptance of Quotation-cum-Order", "Addendum", "Other"}


class SnapshotMiss(PMSError):
    """The snapshot holds no answer for this request (SnapshotPMS never calls PMS)."""


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _forbidden(path: Path) -> bool:
    path = path.resolve()
    return any(path == f or f in path.parents for f in (x.resolve() for x in FORBIDDEN))


# ------------------------------------------------------------------------------------------------ listing

def listing(search_results: list[dict], project_doc_ids: set[str], company_ids: set[str]) -> dict[str, Any]:
    """Classify every document reached by the broad searches; return groups and the unlinked past-work list."""
    groups: dict[str, list[dict]] = {}
    for r in search_results:
        rid, typ = r["id"], r.get("document_type") or ""
        if rid in project_doc_ids or r.get("project_id"):
            g = "project"
        elif rid in company_ids:
            g = "company"
        elif r.get("employee_id") or typ in ("Resume CV", "Certification", "Educational Certificate"):
            g = "personnel (CV / staff certificate)"
        elif r.get("tender_id") or typ in NOT_PROOF_TYPES or "TEST" in str(r.get("project_title") or ""):
            g = "tender file / proposal / test upload"
        elif typ in PAST_WORK_TYPES:
            g = "unlinked past work"
        else:
            g = "unlinked company paper"
        groups.setdefault(g, []).append(r)
    proof = [{"doc_id": r["id"], "kind": "past_work" if g == "unlinked past work" else "company_paper",
              "document_type": r.get("document_type"), "file_name": r.get("file_name"),
              "title": r.get("project_title"), "client": r.get("client"), "document_date": r.get("document_date"),
              "category": r.get("category")}
             for g in ("unlinked past work", "unlinked company paper") for r in groups.get(g, [])]
    return {"groups": {g: len(v) for g, v in sorted(groups.items())}, "unlinked_proof": proof,
            "excluded_examples": {g: [f"{r.get('document_type')}: {r.get('file_name')}" for r in v[:5]]
                                  for g, v in groups.items() if g.startswith(("personnel", "tender"))}}


# ------------------------------------------------------------------------------------------------ take

def take(snap_dir: Path = SNAPSHOT_DIR, *, min_interval: float = 1.0, log=print,
         unlinked_out: Path | None = BAKEOFF / "evidence_bench" / "unlinked_proof.json") -> dict[str, Any]:
    os.umask(0o077)
    snap_dir = Path(snap_dir)
    snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    pms = ReadOnlyPMS(snap_dir / "responses", min_interval=min_interval)
    started = time.time()
    overview = pms.get("overview")
    projects = pms.get("projects", limit=500).get("projects") or []
    company = pms.get("company", full=1).get("company_documents") or []
    pms.get("staff_stats")
    seen: dict[str, dict] = {}
    for q in BROAD_QUERIES:
        for r in pms.get("search", q=q, limit=1000).get("results") or []:
            seen.setdefault(r["id"], r)
    log(f"listing: {len(seen)} documents reached by search; {len(projects)} projects; {len(company)} company docs")
    details = {}
    for i, p in enumerate(projects, 1):
        details[p["id"]] = pms.get("project", id=p["id"])
        if i % 20 == 0:
            log(f"projects {i}/{len(projects)} (network {pms.stats['network_calls']})")
    project_docs = {d["id"]: (pid, d) for pid, det in details.items() for d in det.get("documents") or []}
    company_ids = {d["id"] for d in company}
    lst = listing(list(seen.values()), set(project_docs), company_ids)
    wanted = list(project_docs) + [d for d in company_ids if d not in project_docs] + \
        [x["doc_id"] for x in lst["unlinked_proof"] if x["doc_id"] not in project_docs and x["doc_id"] not in company_ids]
    pages_total, incomplete, failed = 0, [], []
    for i, did in enumerate(wanted, 1):
        out = snap_dir / "docs" / f"{did}.json"
        if out.is_file():
            data = json.loads(out.read_text(encoding="utf-8"))
        else:
            try:
                resp = pms.get("doc", id=did, max_chars=FULL_CHARS)
            except PMSError as error:
                failed.append({"doc_id": did, "error": str(error)[:200]})
                continue
            pages = {str(k): v for k, v in (resp.get("pages") or {}).items()} if isinstance(resp.get("pages"), dict) \
                else {str(n): t for n, t in zip(resp.get("pages_available") or [], resp.get("pages") or [])}
            data = {"document": resp.get("document") or {}, "pages_available": resp.get("pages_available") or [],
                    "pages": pages, "fetched_at": time.time()}
            _write(out, data)
        pages_total += len(data["pages"])
        if any(str(t).startswith("[cut") for t in data["pages"].values()) or \
                len(data["pages"]) < len(data["pages_available"]):
            incomplete.append(did)
        if i % 25 == 0:
            log(f"docs {i}/{len(wanted)} (network {pms.stats['network_calls']}, pages so far {pages_total})")
    versions = {}
    for did in wanted:
        f = snap_dir / "docs" / f"{did}.json"
        if f.is_file():
            m = json.loads(f.read_text(encoding="utf-8"))["document"]
            versions[did] = {k: m.get(k) for k in ("created_at", "version_no", "supersedes_id", "project_id",
                                                   "document_type", "file_name")}
    unreached = sorted(set(project_docs) - set(seen)) + sorted(company_ids - set(seen))
    manifest = {
        "taken_at": time.strftime("%Y-%m-%d %H:%M:%S"), "as_of": overview.get("as_of"),
        "pms_counts": overview.get("counts"), "documents_with_readable_text": overview.get("documents_with_readable_text"),
        "network_requests_this_run": pms.stats["network_calls"], "seconds_this_run": round(time.time() - started),
        "coverage": {"projects": len(details), "project_documents": len(project_docs), "company_documents": len(company),
                     "unlinked_proof_documents": len(lst["unlinked_proof"]), "documents_stored": len(versions),
                     "pages_stored": pages_total, "documents_incomplete": incomplete, "documents_failed": failed,
                     "search_listing_reached": len(seen), "linked_docs_not_reached_by_search": unreached},
        "listing_groups": lst["groups"],
        "projects": {pid: {"title": det.get("title"), "client": det.get("client"), "created_at": det.get("created_at"),
                           "updated_at": det.get("updated_at"),
                           "document_ids": [d["id"] for d in det.get("documents") or []]}
                     for pid, det in details.items()},
        "documents": versions,
        "search_queries_stored": BROAD_QUERIES,
    }
    _write(snap_dir / "manifest.json", manifest)
    if unlinked_out:
        _write(unlinked_out, {"taken_at": manifest["taken_at"], "method": (
            "union of read-only PMS `search` hits for common words (limit 1000 each): " + ", ".join(BROAD_QUERIES)),
            "reached": len(seen), "pms_documents": (overview.get("counts") or {}).get("documents"),
            "groups": lst["groups"], "unlinked_proof": lst["unlinked_proof"],
            "excluded_examples": lst["excluded_examples"]})
    _write(snap_dir / "run_cache_index.json", build_run_cache_index())
    log(json.dumps(manifest["coverage"], ensure_ascii=False)[:2000])
    return manifest


def build_run_cache_index(root: Path = BAKEOFF) -> dict[str, str]:
    """{cache file name: path} over earlier runs' pms_cache folders (newest wins), never entering FORBIDDEN."""
    found: dict[str, tuple[float, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not _forbidden(here / d) and d != "evidence_index"]
        if here.name not in ("pms_cache", "verify_cache"):
            continue
        for name in filenames:
            if not name.endswith(".json") or "__" not in name:
                continue
            p = here / name
            m = p.stat().st_mtime
            if name not in found or m > found[name][0]:
                found[name] = (m, str(p))
    return {k: v for k, (_, v) in sorted(found.items())}


# ------------------------------------------------------------------------------------------------ SnapshotPMS

def _page_spec(spec: str | None, available: list[int]) -> list[int]:
    if not spec:
        return list(available)
    want: set[int] = set()
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            want |= set(range(int(a), int(b) + 1))
        elif part:
            want.add(int(part))
    return [n for n in available if n in want]


def cut_doc(data: dict, pages: str | None, max_chars: int | None) -> dict:
    """A PMS ``doc`` answer from the full stored document: pages in the asked range, filled in order until
    ``max_chars`` is spent (the page that spends it is cut short; later pages are replaced by the cut marker)."""
    available = [int(x) for x in data.get("pages_available") or []]
    budget = int(max_chars) if max_chars not in (None, "") else 12000
    out: dict[str, str] = {}
    for n in _page_spec(pages, available):
        text = data["pages"].get(str(n), "")
        if budget <= 0:
            out[str(n)] = CUT
            continue
        out[str(n)] = text[:budget]
        budget -= len(out[str(n)])
    return {"document": data.get("document") or {}, "pages_available": available, "pages": out}


class SnapshotPMS:
    """Same interface as ``ReadOnlyPMS`` (``get``, ``doc_pages``, ``stats``, ``close``); never calls PMS."""

    def __init__(self, snapshot_dir: Path = SNAPSHOT_DIR, *, replay_dirs: list[Path] | None = None,
                 use_run_caches: bool = True, search_fallback: bool = True, record_dir: Path | None = None):
        self.dir = Path(snapshot_dir)
        if not (self.dir / "manifest.json").is_file():
            raise SnapshotMiss(f"no PMS snapshot at {self.dir} (run: python -m backend.app.qualify.snapshot take)")
        self.manifest = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        self.replay_dirs = [Path(p) for p in (replay_dirs or [])]
        self.run_index: dict[str, str] = {}
        idx = self.dir / "run_cache_index.json"
        if use_run_caches and idx.is_file():
            self.run_index = json.loads(idx.read_text(encoding="utf-8"))
        self.search_fallback = search_fallback
        self.record_dir = Path(record_dir) if record_dir else None  # optional: write answers like a run's pms_cache
        self.offline = True
        self.stats: dict[str, Any] = {"network_calls": 0, "cache_hits": 0, "replayed": 0, "errors": 0, "seconds": 0.0,
                                      "snapshot": 0, "run_cache": 0, "local_search": 0, "misses": 0, "by_command": {}}
        self._docs: dict[str, dict] = {}
        self._corpus: list[tuple[str, dict, dict[int, str]]] | None = None

    def close(self) -> None:
        pass

    def _doc_data(self, doc_id: str) -> dict | None:
        if doc_id not in self._docs:
            f = self.dir / "docs" / f"{doc_id}.json"
            self._docs[doc_id] = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
        return self._docs[doc_id]

    def _stored(self, name: str) -> tuple[Any, str] | None:
        f = self.dir / "responses" / name
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))["response"], "snapshot"
        for d in self.replay_dirs:
            if (d / name).is_file():
                return json.loads((d / name).read_text(encoding="utf-8"))["response"], "run_cache"
        if name in self.run_index and Path(self.run_index[name]).is_file():
            return json.loads(Path(self.run_index[name]).read_text(encoding="utf-8"))["response"], "run_cache"
        return None

    def get(self, command: str, **args: Any) -> Any:
        clean = check_read(command, args, "GET")
        name = ReadOnlyPMS.cache_name(command, clean)
        by = self.stats["by_command"].setdefault(command, {"network": 0, "cached": 0})
        got: tuple[Any, str] | None = None
        if command == "doc" and clean.get("id"):
            data = self._doc_data(clean["id"])
            if data is not None:
                got = cut_doc(data, clean.get("pages"), clean.get("max_chars")), "snapshot"
        if got is None:
            got = self._stored(name)
        if got is None and command == "search" and self.search_fallback:
            got = self.local_search(clean.get("q", ""), limit=int(clean.get("limit") or 10),
                                    type=clean.get("type"), since=clean.get("since"), until=clean.get("until")), \
                "local_search"
        if got is None:
            self.stats["misses"] += 1
            self.stats["errors"] += 1
            raise SnapshotMiss(f"PMS snapshot has no answer for {command} {clean} (SnapshotPMS never calls PMS; "
                               f"snapshot {self.manifest.get('taken_at')})")
        response, source = got
        self.stats[source] += 1
        self.stats["cache_hits" if source != "run_cache" else "replayed"] += 1
        by["cached"] += 1
        if self.record_dir:
            _write(self.record_dir / name, {"command": command, "args": clean, "fetched_at": time.time(),
                                            "source": source, "response": response})
        return response

    def doc_pages(self, doc_id: str, pages: str | None = None, max_chars: int | None = 12000):
        from .pms_client import pages_of
        data = self.get("doc", id=doc_id, pages=pages, max_chars=max_chars)
        return data.get("document") or {}, pages_of(data)

    # refuse every write-shaped entry point, like ReadOnlyPMS
    def post(self, *_: Any, **__: Any) -> Any:
        from .pms_client import PMSWriteRefused
        raise PMSWriteRefused("PMS is read-only here: POST refused")

    put = patch = delete = post

    def request(self, method: str, command: str, **args: Any) -> Any:
        check_read(command, args, method)
        return self.get(command, **args)

    # ---------------------------------------------------------------- local search (stand-in for PMS search)

    def corpus(self) -> list[tuple[str, dict, dict[int, str]]]:
        if self._corpus is None:
            self._corpus = []
            for f in sorted((self.dir / "docs").glob("*.json")):
                data = json.loads(f.read_text(encoding="utf-8"))
                pages = {int(k): v for k, v in data["pages"].items()}
                self._corpus.append((f.stem, data["document"], pages))
        return self._corpus

    def local_search(self, q: str, limit: int = 10, type: str | None = None, since: str | None = None,
                     until: str | None = None) -> dict[str, Any]:
        """Case-insensitive word search over the snapshot's documents (file name, title, client, page text).
        Ranked by the number of query words found, then the number of hits. NOT PMS's search."""
        words = [w for w in re.findall(r"[a-z0-9]+", (q or "").lower()) if w]
        rows = []
        for did, meta, pages in self.corpus():
            if type and meta.get("document_type") != type:
                continue
            ddate = str(meta.get("document_date") or "")
            if since and ddate and ddate[:4] < str(since)[:4]:
                continue
            if until and ddate and ddate[:4] > str(until)[:4]:
                continue
            head = " ".join(str(meta.get(k) or "") for k in ("file_name", "title", "client_name", "project_title"))
            low_pages = {n: t.lower() for n, t in pages.items()}
            found, hits, matches = 0, 0, []
            for w in words:
                rx = re.compile(r"\b" + re.escape(w))
                in_head = bool(rx.search(head.lower()))
                page_hits = [(n, m) for n, t in low_pages.items() for m in [rx.search(t)] if m]
                if in_head or page_hits:
                    found += 1
                    hits += len(page_hits) + (3 if in_head else 0)
                    for n, m in page_hits[:1]:
                        s = max(0, m.start() - 70)
                        matches.append({"page": n, "text": pages[n][s:s + 160]})
            if found:
                rows.append((found, hits, did, meta, matches[:3]))
        rows.sort(key=lambda r: (-r[0], -r[1], r[2]))
        results = [{"id": did, "file_name": meta.get("file_name"), "document_type": meta.get("document_type"),
                    "client": meta.get("client_name"), "project_title": meta.get("project_title"),
                    "document_date": meta.get("document_date"), "project_id": meta.get("project_id"),
                    "category": meta.get("category"), "tender_id": meta.get("tender_id"),
                    "employee_id": meta.get("employee_id"), "matches": matches}
                   for found, hits, did, meta, matches in rows[:limit]]
        return {"count": len(rows), "results": results, "_source": "snapshot_local_search",
                "_note": "local text search over the PMS snapshot's documents; a stand-in for PMS search, not its ranking"}


class StaffSnapshotPMS(SnapshotPMS):
    """SnapshotPMS that also answers ``staff`` and ``staff_stats`` and holds the CVs and certificates, from a second folder (``staff.json``, ``docs/``). Kept apart:
    a search without a document type never returns a CV."""

    def __init__(self, staff_dir: Path = SNAPSHOT_DIR.with_name("snapshot_staff"), **kw: Any):
        super().__init__(**kw)
        self.staff_dir = Path(staff_dir)
        data = json.loads((self.staff_dir / "staff.json").read_text(encoding="utf-8"))
        self.staff, self.staff_stats = data["staff"], data["staff_stats"]
        self._staff_corpus: list[tuple[str, dict, dict[int, str]]] | None = None

    def _doc_data(self, doc_id: str) -> dict | None:
        got = super()._doc_data(doc_id)
        path = self.staff_dir / "docs" / f"{doc_id}.json"
        if got is None and re.fullmatch(r"[0-9a-f]{24}", doc_id) and path.is_file():
            got = self._docs[doc_id] = json.loads(path.read_text(encoding="utf-8"))
        return got

    def get(self, command: str, **args: Any) -> Any:
        clean = check_read(command, args, "GET")
        if command == "staff_stats":
            return self.staff_stats
        if command == "staff":
            unknown = set(clean) - {"company", "designation", "cert"}
            if unknown:
                raise SnapshotMiss(f"the staff snapshot cannot filter by {', '.join(sorted(unknown))}")
            low = {k: v.lower() for k, v in clean.items()}
            rows = [p for p in self.staff if low.get("company", str(p.get("company")).lower()) == str(p.get("company")).lower()
                    and low.get("designation", "") in str(p.get("designation") or "").lower()
                    and (not low.get("cert") or any(low["cert"] in str(c).lower() for c in p.get("certifications") or []))]
            return {"count": len(rows), "staff": [dict(p) for p in rows]}
        if command == "search" and clean.get("type") in ("Resume CV", "Certification", "Educational Certificate"):
            own, self._corpus = self._corpus, self._papers()
            try:
                return self.local_search(clean.get("q", ""), limit=int(clean.get("limit") or 10), type=clean["type"])
            finally:
                self._corpus = own
        return super().get(command, **args)

    def _papers(self) -> list[tuple[str, dict, dict[int, str]]]:
        if self._staff_corpus is None:
            self._staff_corpus = [(f.stem, d["document"], {int(k): v for k, v in d["pages"].items()}) for f in sorted((self.staff_dir / "docs").glob("*.json"))
                                  if (d := json.loads(f.read_text(encoding="utf-8")))]
        return self._staff_corpus


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.app.qualify.snapshot")
    ap.add_argument("action", choices=["take", "status", "search", "index-run-caches"])
    ap.add_argument("query", nargs="?")
    ap.add_argument("--dir", type=Path, default=SNAPSHOT_DIR)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--min-interval", type=float, default=1.0)
    a = ap.parse_args(argv)
    if a.action == "take":
        take(a.dir, min_interval=max(1.0, a.min_interval), log=lambda m: print(m, flush=True))
    elif a.action == "status":
        m = json.loads((a.dir / "manifest.json").read_text(encoding="utf-8"))
        print(json.dumps({k: m[k] for k in ("taken_at", "network_requests_this_run", "coverage", "listing_groups")},
                         indent=1, ensure_ascii=False))
    elif a.action == "index-run-caches":
        os.umask(0o077)
        idx = build_run_cache_index()
        _write(a.dir / "run_cache_index.json", idx)
        print(len(idx), "cached answers indexed")
    else:
        r = SnapshotPMS(a.dir, use_run_caches=False).local_search(a.query or "", limit=a.limit)
        print(json.dumps(r, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
