"""The one-command development run: nothing is asked without release, nothing is lost, a second start goes on."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmark"))
import read_terms_all as run  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    for s in run.SETS:
        (tmp_path / s).mkdir(parents=True)
    for name, pages in (("a", [{"file": "r.pdf", "page": 1, "text": "EMD of Rs 5"}]), ("b", [{"file": "r.pdf", "page": 1, "text": "", "method": "read_failed"}]), ("c", None)):
        d = tmp_path / run.SETS[0] / name / "system"
        d.mkdir(parents=True)
        if pages is not None:
            (d / "pages.json").write_text(json.dumps(pages))
            (d / "rubric.json").write_text("{}")
    real = run.tenders
    monkeypatch.setattr(run, "tenders", lambda: real(tmp_path))
    return tmp_path


def _summary(root, sub):
    return {r["tender"]: r for r in json.loads((root / "out" / sub / "summary.json").read_text())}


def test_a_dry_run_asks_nobody_and_names_every_tender(root, monkeypatch):
    monkeypatch.setattr(run, "Gateway", lambda *_: pytest.fail("a request was about to be made"))
    assert run.main(["--out", str(root / "out"), "--dry-run"]) == 2
    got = _summary(root, "dry")
    assert set(got) == {"a", "b", "c"} and not got["a"]["gaps"] and "scan" in got["b"]["gaps"][0] and "no PDF" in got["c"]["gaps"][0]


def test_without_release_nothing_starts(root):
    with pytest.raises(SystemExit):
        run.main(["--out", str(root / "out")])


def test_a_second_start_asks_only_what_is_missing(root, monkeypatch):
    made, limits = [], []

    def gateway(cfg):
        limits.append(cfg.rubric_max_inflight)
        gw = run.DryGateway()
        if len(made) == 0:
            gw.chat = lambda **_: run.CallResult("", "", "stop", {})  # the first tender gets no answer
        made.append(gw)
        return gw

    monkeypatch.setattr(run, "Gateway", gateway)
    (root / run.SETS[0] / "b" / "system" / "pages.json").write_text(json.dumps([{"file": "r.pdf", "page": 1, "text": "EMD of Rs 7", "method": "read_failed"}]))
    monkeypatch.setattr(run, "REQUESTS", 1)
    args = ["--out", str(root / "out"), "--gpu-released"]
    run.main(args)
    assert len(made) == 2 and set(limits) == {1}
    run.main(args)
    got = _summary(root, "run")
    assert len(made) == 3 and "reused" not in got["a"] and not got["a"]["gaps"]  # a had no answer and is asked again
    assert got["b"]["reused"] and "scan" in got["b"]["gaps"][0]  # a poor scan is kept, and still said
    monkeypatch.setattr(run, "code_key", lambda: "changed")
    run.main(args)
    assert len(made) == 5


def test_no_more_than_three_requests_at_once():
    assert run.REQUESTS == 3


def test_a_typed_pdf_without_a_run_is_read_from_its_text(root):
    import pymupdf

    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "EMD of Rs 5")
        doc.new_page()
        doc.save(root / run.SETS[0] / "c" / "rfp.pdf")
    run.main(["--out", str(root / "out"), "--dry-run"])
    got = _summary(root, "dry")["c"]
    assert got["gaps"] == [] and got["counts"]["pages_asked"] == 1 and got["counts"]["pages_blank"] == 1


def test_one_tender_that_fails_does_not_stop_the_others(root, monkeypatch):
    (root / run.SETS[0] / "a" / "system" / "rubric.json").write_text("{broken")
    run.main(["--out", str(root / "out"), "--dry-run"])
    got = _summary(root, "dry")
    assert "the run failed" in got["a"]["gaps"][0] and set(got) == {"a", "b", "c"}


def test_a_change_in_any_part_of_the_reading_voids_older_answers(monkeypatch):
    names = {m.__name__.rsplit(".", 1)[-1] for m in run.READING}
    assert names == {"commercial_financial", "list_reader", "term_words"}
    before = run.code_key()
    monkeypatch.setattr(run, "READING", run.READING[:2])
    assert run.code_key() != before
