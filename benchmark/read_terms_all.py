"""The extra pass for contract and price terms on every development tender, in one command. Saved pages are used, or the text layer of a typed PDF; no OCR.

    python benchmark/read_terms_all.py --out DIR --dry-run         no request: counts tenders, pages and calls
    python benchmark/read_terms_all.py --out DIR --gpu-released    the real run, only after the coordinator has released the GPU

At most 2 requests are open at once, over all tenders together (the model is shared). A second start goes on where the first one stopped: a tender
that is complete with this prompt and this code is not asked again. summary.json and summary.txt name every tender, also those that failed or have
neither saved pages nor a PDF. Exit code 2 when any tender is missing something.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import read_terms  # noqa: E402
from backend.app.rubric import commercial_financial as reading, list_reader, term_words  # noqa: E402
from backend.app.rubric.gateway import CallResult, Gateway  # noqa: E402
from backend.app.settings import settings  # noqa: E402

ROOT = Path("/home/ubuntu/work")
SETS = ("train_pool/batch1", "train_pool/batch2", "train_pool/batch3", "train_pool/setB", "train_pool/setC", "profile_test")  # development tenders only
RUNS = ("system_v2", "system", "extract")
REQUESTS = 2
SCAN = "could not be read from the scan"
READING = (reading, list_reader, term_words)  # a change in any of them makes older answers void


class DryGateway:
    """Answers 'no rows' without any request."""

    def __init__(self):
        self.calls = []

    def chat(self, **kw):
        self.calls.append({"purpose": kw["purpose"], "model": kw["model"], "response_model": kw["model"]})
        return CallResult('{"rows": []}', "", "stop", {}, {"response_model": kw["model"]})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


def tenders(root: Path = ROOT) -> dict[str, Path | None]:
    """name -> the run whose pages are used, or the tender's folder when only its PDFs are there; None when there is neither."""
    out = {}
    for d in sorted(d for s in SETS for d in (root / s).iterdir() if d.is_dir()):
        out[d.name] = next((d / r for r in RUNS if (d / r / "pages.json").is_file() and (d / r / "rubric.json").is_file()), d if any(d.rglob("*.pdf")) else None)
    return out


def code_key() -> str:
    """Changes with the prompt, the reading code, the word checks or the shared reader: older answers are then asked again."""
    return hashlib.sha256(b"".join(Path(m.__file__).read_bytes() for m in READING)).hexdigest()[:16]


def one(name: str, run: Path, out: Path, gateway, key: str) -> dict:
    mark = out / name / "done.json"
    try:
        old = json.loads(mark.read_text(encoding="utf-8"))
        if old["key"] == key and all(SCAN in g for g in old["gaps"]):  # asking again does not make a scan readable
            return {**old, "reused": True}
    except (OSError, ValueError, KeyError):
        pass
    start = time.monotonic()
    try:
        got = read_terms.read(run, out / name, gateway)
    except Exception as error:  # noqa: BLE001 - one tender never stops the others
        got = {"gaps": [f"the run failed: {type(error).__name__}: {error}"[:300]]}
    row = {"tender": name, "key": key, **got, "seconds": round(time.monotonic() - start)}
    (out / name).mkdir(parents=True, exist_ok=True)
    mark.write_text(json.dumps(row, indent=1, ensure_ascii=False), encoding="utf-8")
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", help="part of a tender's name")
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument("--dry-run", action="store_true")
    how.add_argument("--gpu-released", action="store_true")
    how.add_argument("--replay", type=Path, metavar="RUN", help="the kept answers of an earlier run (its folder run/) through today's rules; asks nobody")
    a = ap.parse_args(argv)
    cfg = replace(settings, rubric_max_inflight=REQUESTS)
    out, key = a.out / ("dry" if a.dry_run else "replay" if a.replay else "run"), "dry" if a.dry_run else f"replay {time.time()}" if a.replay else code_key()

    def gateway(name: str):
        if a.dry_run:
            return DryGateway
        if a.replay:
            return lambda: read_terms.Replay(json.loads((a.replay / name / "raw.json").read_text(encoding="utf-8")))
        return lambda: Gateway(cfg)

    todo = {n: r for n, r in tenders().items() if not a.only or a.only in n}
    rows = [{"tender": n, "gaps": ["no saved pages and no PDF: this tender is not read"]} for n, r in todo.items() if r is None]
    with cf.ThreadPoolExecutor(REQUESTS) as ex:  # tenders side by side keep the places busy; the gateway holds the limit
        jobs = [ex.submit(one, n, r, out, gateway(n), key) for n, r in todo.items() if r is not None]
        for job in cf.as_completed(jobs):
            rows.append(job.result())
            print(line(rows[-1]), flush=True)
    rows.sort(key=lambda r: r["tender"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    faulty = [r for r in rows if r["gaps"]]
    text = "\n".join([*map(line, rows), f"{len(rows)} tenders, {len(faulty)} with something missing, {sum(r.get('calls', 0) for r in rows)} calls"])
    (out / "summary.txt").write_text(text + "\n", encoding="utf-8")
    print(text.splitlines()[-1])
    return 2 if faulty else 0


def line(r: dict) -> str:
    n = f"{r.get('terms', 0):3} terms {r.get('rules', 0):3} rules {r.get('lines', 0):3} lines {r.get('findings', 0):2} findings {r.get('conflicts', 0):2} conflicts {r.get('calls', 0):3} calls {r.get('seconds', 0):4} s"
    return f"{r['tender']:32} {n}{' (kept)' if r.get('reused') else ''}" + "".join(f"\n    ! {g}" for g in r["gaps"])


if __name__ == "__main__":
    sys.exit(main())
