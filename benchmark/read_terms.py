"""Contract terms and price form of a tender whose pages were read before (pages.json of a run): only the extra pass, no page is read again.

    python benchmark/read_terms.py <run dir with pages.json and rubric.json> <out dir>

Writes rubric.json (the old rubric with the new blocks), findings.json (flags and traps) and prints what is missing. Exit code 2 when it is not complete.
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.commercial import flags, profile  # noqa: E402
from backend.app.rubric import commercial_financial as cf  # noqa: E402
from backend.app.rubric.gateway import CallResult, Gateway, GatewayError  # noqa: E402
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


class Keep:
    """The gateway, with every answer kept beside its question: rules can be tried again without the model."""

    def __init__(self, inner):
        self.inner, self.raw = inner, []

    @property
    def calls(self):
        return self.inner.calls

    def chat(self, **kw):
        got = self.inner.chat(**kw)
        self.raw.append({"asked": asked(kw), "content": got.content, "finish": got.finish_reason, "model": got.telemetry.get("response_model")})
        return got


class Replay:
    """Gives the kept answers again and asks nobody. A question that was never asked is an error, never an empty answer."""

    def __init__(self, raw: list[dict]):
        self.raw, self.calls = {x["asked"]: x for x in raw}, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def chat(self, **kw):
        x = self.raw.get(asked(kw))
        self.calls.append({"purpose": kw["purpose"], "model": kw["model"], "response_model": x and x["model"]})
        if x is None:
            raise GatewayError("NOT_KEPT", "this question was not asked in the kept run")
        return CallResult(x["content"], "", x["finish"], {})


def asked(kw: dict) -> str:
    """The pages of a question; the prompt is left out, so a replay tries rules, never a new prompt."""
    return hashlib.sha256(kw["messages"][-1]["content"].encode()).hexdigest()


def read(run: Path, out: Path, gateway=lambda: Gateway(settings)) -> dict:
    """Reads one tender and writes rubric.json, findings.json and calls.json into ``out``; gives the counts and what is missing."""
    saved = (run / "pages.json").is_file()
    rubric = json.loads((run / "rubric.json").read_text(encoding="utf-8")) if saved else {}
    base, amendments = split(json.loads((run / "pages.json").read_text(encoding="utf-8")) if saved else typed_pages(run), (rubric.get("extraction") or {}).get("file_roles"))
    out.mkdir(parents=True, exist_ok=True)
    with gateway() as gw:
        keep = Keep(gw)
        gaps = cf.add(rubric, base, amendments, lambda: keep, settings)
        calls = list(gw.calls)
    limits = profile.load()
    seen = flags.view(rubric, limits)
    for name, data in (("raw", keep.raw), ("calls", calls), ("rubric", rubric), ("findings", seen)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"terms": len(rubric["commercial_terms"]), "rules": len(rubric["price_rules"]), "lines": len(rubric["price_schedule"]), "findings": len(seen["findings"]) + len(seen["term_findings"]), "conflicts": sum(f["kind"] == "conflict" for f in seen["findings"] + seen["term_findings"]), "calls": len(calls),
            "counts": rubric["block_status"]["commercial_terms"]["counts"], "gaps": gaps}


def main(run: Path, out: Path) -> int:
    got = read(run, out)
    print(f"{run.parent.name}: {got}")
    return 2 if got["gaps"] else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
