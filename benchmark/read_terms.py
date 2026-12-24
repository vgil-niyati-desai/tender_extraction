"""Contract terms and price form of a tender whose pages were read before (pages.json of a run): only the extra pass, no page is read again.

    python benchmark/read_terms.py <run dir with pages.json and rubric.json> <out dir>

Writes rubric.json (the old rubric with the new blocks), findings.json (flags and traps) and prints what is missing. Exit code 2 when it is not complete.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.commercial import flags, profile  # noqa: E402
from backend.app.financial.checks import findings  # noqa: E402
from backend.app.rubric import commercial_financial as cf  # noqa: E402
from backend.app.rubric.gateway import Gateway  # noqa: E402
from backend.app.settings import settings  # noqa: E402


def split(pages: list[dict]) -> tuple[list[dict], list[tuple[str, list[dict]]]]:
    base, amendments = [], {}
    for p in pages:
        (base if p.get("role") != "amendment" else amendments.setdefault(p["file"], [])).append(p)
    return base, list(amendments.items())


def main(run: Path, out: Path) -> int:
    rubric = json.loads((run / "rubric.json").read_text(encoding="utf-8"))
    base, amendments = split(json.loads((run / "pages.json").read_text(encoding="utf-8")))
    out.mkdir(parents=True, exist_ok=True)
    with Gateway(settings) as gw:
        gaps = cf.add(rubric, base, amendments, lambda: gw, settings)
        (out / "calls.json").write_text(json.dumps(gw.calls, indent=1), encoding="utf-8")
    (out / "rubric.json").write_text(json.dumps(rubric, indent=1, ensure_ascii=False), encoding="utf-8")
    limits = profile.load()
    seen = {"flags": [{**r, **flags.flag(r, limits)} for r in rubric["commercial_terms"]], "findings": findings(rubric)}
    (out / "findings.json").write_text(json.dumps(seen, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{run.parent.name}: {len(rubric['commercial_terms'])} terms, {len(rubric['price_rules'])} price rules, {len(rubric['price_schedule'])} lines, {len(seen['findings'])} findings, "
          f"{rubric['block_status']['commercial_terms']['counts']}", *gaps, sep="\n  ")
    return 2 if gaps else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
