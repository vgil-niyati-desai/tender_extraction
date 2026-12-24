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


def split(pages: list[dict], roles: dict[str, str] | None = None) -> tuple[list[dict], list[tuple[str, list[dict]]]]:
    """``roles``: what the saved run found each file to be (extraction.file_roles); a file without one governs nothing."""
    base, amendments = [], {}
    for p in pages:
        p["doc_role"] = (roles or {}).get(p["file"], "")
        (base if p.get("role") != "amendment" else amendments.setdefault(p["file"], [])).append(p)
    return base, list(amendments.items())


def typed_pages(folder: Path) -> list[dict]:
    """Pages of typed PDFs that no run has read yet, from their own text layer. A page without text is a picture: named as not read."""
    import pymupdf

    out = []
    for pdf in sorted(folder.rglob("*.pdf")):
        with pymupdf.open(pdf) as doc:
            for n, page in enumerate(doc, 1):
                text = page.get_text()
                out.append({"file": pdf.name, "page": n, "text": text, "typed": text, "method": "digital" if text.strip() or not page.get_images() else "read_failed", "role": "rfp"})
    return out


def read(run: Path, out: Path, gateway=lambda: Gateway(settings)) -> dict:
    """Reads one tender and writes rubric.json, findings.json and calls.json into ``out``; gives the counts and what is missing."""
    saved = (run / "pages.json").is_file()
    rubric = json.loads((run / "rubric.json").read_text(encoding="utf-8")) if saved else {}
    base, amendments = split(json.loads((run / "pages.json").read_text(encoding="utf-8")) if saved else typed_pages(run), (rubric.get("extraction") or {}).get("file_roles"))
    out.mkdir(parents=True, exist_ok=True)
    with gateway() as gw:
        gaps = cf.add(rubric, base, amendments, lambda: gw, settings)
        calls = list(gw.calls)
    limits = profile.load()
    seen = {"flags": [{**r, **flags.flag(r, limits)} for r in rubric["commercial_terms"]], "findings": findings(rubric)}
    for name, data in (("calls", calls), ("rubric", rubric), ("findings", seen)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"terms": len(rubric["commercial_terms"]), "rules": len(rubric["price_rules"]), "lines": len(rubric["price_schedule"]), "findings": len(seen["findings"]), "calls": len(calls),
            "counts": rubric["block_status"]["commercial_terms"]["counts"], "gaps": gaps}


def main(run: Path, out: Path) -> int:
    got = read(run, out)
    print(f"{run.parent.name}: {got}")
    return 2 if got["gaps"] else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
