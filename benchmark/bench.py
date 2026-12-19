"""Verification run: the chosen pipeline configuration on every tender pack, in parallel, then scoring.

The base RFP goes in the RFP box (a user knows which file is the RFP). Every other tender PDF/HTML/TXT goes in
the amendments box, as a user would upload it; the pipeline has to sort duplicates and notices itself. BOQ sheets
and the official results folder are not uploaded. Scores raw model output (rubric_raw.json) and the final
validated output (rubric.json) against the hand-built keys.

Usage: python3 -I bench.py --round r1 [--only t1,t2] [--jobs 6] [--set small|large] [-- <pipeline flags>]
Paths (env, or the matching --app/--python/--sources/--out options): BENCH_APP (pipeline checkout, default: this
repository), BENCH_PYTHON (interpreter with its requirements, default: the current one), BENCH_SOURCES (tender files,
default: benchmark/sources), BENCH_OUT (runs and scores, default: benchmark/bench).
"""
import argparse
import concurrent.futures as cf
import json
import os
import shutil
import sys
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path(os.environ.get("BENCH_APP", HERE.parent))  # pipeline checkout (a frozen copy keeps rounds comparable)
PY = Path(os.environ.get("BENCH_PYTHON", sys.executable))
SOURCES = Path(os.environ.get("BENCH_SOURCES", HERE / "sources"))
OUT = Path(os.environ.get("BENCH_OUT", HERE / "bench"))


def plan(tid: str):
    key = json.loads((HERE / "keys" / f"{tid}.json").read_text())
    src = SOURCES / tid
    base = [f["name"] for f in key["files"] if f["role"] == "base_rfp"]
    skip = {f["name"] for f in key["files"] if f["role"] in ("superseded", "excluded", "boq")} | {"SOURCE.md"}
    rfp = [src / b for b in base]
    amend = [p for p in sorted(src.rglob("*")) if p.is_file() and p.name not in base and p.name not in skip
             and "_official_results" not in p.parts and "cand" not in p.parts
             and p.suffix.lower() in (".pdf", ".html", ".htm", ".txt")]
    return rfp, amend


def run(tid: str, rnd: str, flags=(), pages_only=False) -> dict:
    rfp, amend = plan(tid)
    out = OUT / rnd / tid
    out.mkdir(parents=True, exist_ok=True)
    shared = OUT / "pages" / tid / "page-cache"
    if not pages_only and shared.exists() and not (out / "page-cache").exists():
        shutil.copytree(shared, out / "page-cache")  # pages are read once, shared by every configuration
    cmd = [str(PY), "-m", "backend.app.rubric_cli", "--out", str(out), *flags] + (["--pages-only"] if pages_only else [])
    for p in rfp:
        cmd += ["--rfp", str(p)]
    for p in amend:
        cmd += ["--amendment", str(p)]
    t0 = time.time()
    with open(out / "run.log", "w") as log:
        rc = subprocess.run(cmd, cwd=APP, stdout=log, stderr=subprocess.STDOUT).returncode
    res = {"tender": tid, "rc": rc, "seconds": round(time.time() - t0), "rfp": [p.name for p in rfp], "amendments": [p.name for p in amend]}
    for kind in ("rubric_raw", "rubric"):
        f = out / f"{kind}.json"
        if f.exists():
            s = subprocess.run([str(PY), "-I", str(HERE / "score_v2.py"), "--key", str(HERE / "keys" / f"{tid}.json"),
                                "--rubric", str(f), "--sources", str(SOURCES / tid), "--json", str(out / f"score_{kind}.json")],
                               capture_output=True, text=True)
            (out / f"score_{kind}.txt").write_text(s.stdout + s.stderr)
            try:
                sc = json.loads((out / f"score_{kind}.json").read_text())
                res[kind] = {"accuracy": sc["accuracy"], "passed": sc["passed"], "total": sc["total"], "by_section": sc["by_section"], "ambiguities": sc["ambiguities_found"]}
            except Exception as e:  # noqa: BLE001
                res[kind] = {"error": str(e)}
    tel = out / "telemetry.json"
    if tel.exists():
        try:
            t = json.loads(tel.read_text())
            calls = t.get("calls", t) if isinstance(t, dict) else t
            res["calls"] = len(calls)
            res["tokens"] = sum(int((c.get("usage") or {}).get("total_tokens") or c.get("total_tokens") or 0) for c in calls if isinstance(c, dict))
        except Exception:  # noqa: BLE001
            pass
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--set", default="", help="small | large | (all)")
    ap.add_argument("--pages-only", action="store_true", help="read pages into bench/pages/<tender> (shared cache)")
    ap.add_argument("--app", help="pipeline checkout (BENCH_APP)")
    ap.add_argument("--python", help="interpreter (BENCH_PYTHON)")
    ap.add_argument("--sources", help="tender files (BENCH_SOURCES)")
    ap.add_argument("--out", help="runs and scores (BENCH_OUT)")
    ap.add_argument("flags", nargs="*", help="pipeline flags after --, e.g. -- --mode sectioned --first-think off")
    a = ap.parse_args()
    APP, PY = Path(a.app or APP), Path(a.python or PY)
    SOURCES, OUT = Path(a.sources or SOURCES), Path(a.out or OUT)
    tids = [t.strip() for t in a.only.split(",") if t.strip()] or sorted(p.stem for p in (HERE / "keys").glob("*.json"))
    if a.set == "small":
        tids = [t for t in tids if t.startswith("small-") or t == "bihar-ites"]
    elif a.set == "large":
        tids = [t for t in tids if not t.startswith("small-")]
    rnd = "pages" if a.pages_only else a.round
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        results = list(ex.map(lambda t: run(t, rnd, a.flags, a.pages_only), tids))
    if a.pages_only:
        for r in results:
            print(r["tender"], "rc", r["rc"], r["seconds"], "s")
        raise SystemExit(0)
    (OUT / rnd).mkdir(parents=True, exist_ok=True)
    (OUT / rnd / "summary.json").write_text(json.dumps(results, indent=2))
    for r in results:
        raw, fin = r.get("rubric_raw", {}), r.get("rubric", {})
        print(f"{r['tender']:<16} rc={r['rc']} {r['seconds']:>5}s calls={r.get('calls')} tokens={r.get('tokens')}  raw={raw.get('accuracy')}%  final={fin.get('accuracy')}% {fin.get('by_section')} amb={fin.get('ambiguities')}")
