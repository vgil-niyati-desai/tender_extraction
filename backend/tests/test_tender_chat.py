"""Tender chat: the agent loop (stubbed model + stubbed TenderDetail client), conversations, and the import
(explicit user action only, deduped by TDR, daily cap). No network, no model."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.app import job_views, rubric_api
from backend.app.main import app
from backend.app.rubric import jobs
from backend.app.tender_chat import agent, store
from backend.app.tender_chat import api as chat_api
from backend.app.tenderdetail import importer
from backend.app.tenderdetail.client import TenderDetailError
from backend.app.tenderdetail.parse import parse_notice, parse_search
from rubric_helpers import make_settings

FIX = Path(__file__).parent / "fixtures" / "tenderdetail"
TDR = "59066887"


def _pdf(text: str, pages: int = 2) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 100), f"{text} page {i + 1}", fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


class FakeClient:
    """Answers from the saved fixtures; counts calls; nothing is cached unless asked."""

    def __init__(self):
        self.searches: list[tuple] = []
        self.notices: list[str] = []
        self.downloads: list[str] = []
        self.live = parse_search((FIX / "search_live.html").read_text())
        self.closed = parse_search((FIX / "search_closed.html").read_text())
        self.notice_data = parse_notice((FIX / "notice.html").read_text())

    def search(self, keywords, *, status="live", state="", page=1):
        self.searches.append((keywords, status, state, page))
        found = self.live if status == "live" else self.closed
        rows = found["rows"] if keywords.casefold() != "nothing here" else []
        return {"keywords": keywords, "status": status, "state": state, "page": page,
                "total": len(rows) and found["total"], "rows": rows, "cached": False}

    def notice(self, tdr):
        self.notices.append(tdr)
        if tdr != TDR:
            raise TenderDetailError("TD_NOT_FOUND", f"TDR {tdr} was not found on TenderDetail.")
        return {**self.notice_data, "tdr": tdr, "status": "live", "card": self.live["rows"][0], "cached": False}

    def _cached(self, kind, key):
        return None

    def download(self, url, max_bytes):
        self.downloads.append(url)
        return _pdf("Corrigendum 1 to the RFP" if "specification" in url else "Request for proposal", 3)


def tool_call(name, **args):
    return {"id": f"c-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptedModel:
    """Returns the scripted messages in order; records what it was sent."""

    def __init__(self, *messages):
        self.script = list(messages)
        self.seen: list[tuple[list, list | None]] = []

    def __call__(self, messages, tools):
        self.seen.append((messages, tools))
        return self.script.pop(0) if self.script else {"content": "Done."}


@pytest.fixture()
def conv(tmp_path, monkeypatch):
    monkeypatch.setenv("TENDER_DATA_DIR", str(tmp_path / "data"))
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(jobs, "settings", cfg)
    return store.new("A. Evaluator")


def test_search_then_answer_shows_cards_and_records_seen(conv):
    client = FakeClient()
    model = ScriptedModel({"content": "", "tool_calls": [tool_call("search_tenders", keywords="website development")]},
                          {"content": f"Two live tenders; TDR {TDR} (ICAR, Lucknow) closes 15 Jan."})
    reply = agent.respond(conv, "website development tender", client=client, model=model)
    assert client.searches == [("website development", "live", "", 1)]
    assert reply["text"].startswith("Two live tenders")
    assert [c["tdr"] for c in reply["cards"]] == [TDR]  # the tender the reply names first
    assert [c["tdr"] for c in reply["more"]] == ["58863085"]
    assert reply["steps"][0]["text"].startswith("Searched “website development”, live: 2 found")
    assert set(conv["seen"]) == {TDR, "58863085"}
    assert conv["budget"]["td_calls"] == 1 and conv["budget"]["model_calls"] == 2
    tools = {t["function"]["name"] for t in model.seen[0][1]}
    assert tools == {"search_tenders", "open_notice", "propose_import"}  # no import tool exists
    assert "ALL the keywords" in model.seen[0][0][0]["content"]
    # the tool result the model saw is compact JSON
    tool_msg = next(m for m in conv["history"] if m["role"] == "tool")
    assert json.loads(tool_msg["content"])["results"][0]["rows"][0]["tdr"] == TDR


def test_a_vague_request_gets_a_question_not_a_search(conv):
    client = FakeClient()
    model = ScriptedModel({"content": "Which state, and is it works or IT? Live tenders only?"})
    reply = agent.respond(conv, "find me a tender", client=client, model=model)
    assert client.searches == [] and reply["cards"] == [] and reply["text"].startswith("Which state")


def test_bad_arguments_are_returned_to_the_model(conv):
    client = FakeClient()
    model = ScriptedModel(
        {"tool_calls": [tool_call("search_tenders", keywords="core banking software for cooperative banks in india")]},
        {"tool_calls": [tool_call("search_tenders", keywords="core banking", state="Narnia")]},
        {"tool_calls": [tool_call("search_tenders", keywords="core banking", state="maharashtra", status="all")]},
        {"content": "Found some."})
    agent.respond(conv, "core banking", client=client, model=model)
    tool_results = [json.loads(m["content"]) for m in conv["history"] if m["role"] == "tool"]
    assert "Too many words" in tool_results[0]["error"]
    assert "Unknown state" in tool_results[1]["error"]
    assert client.searches == [("core banking", "live", "Maharashtra", 1), ("core banking", "closed", "Maharashtra", 1)]


def test_the_model_cannot_import(conv, monkeypatch):
    client = FakeClient()
    created = []
    monkeypatch.setattr(jobs, "create", lambda *a, **k: created.append(a))
    model = ScriptedModel({"tool_calls": [tool_call("search_tenders", keywords="website development")]},
                          {"tool_calls": [tool_call("import_tender", tdr_id=TDR)]},
                          {"tool_calls": [tool_call("propose_import", tdr_id=TDR)]},
                          {"content": f"Press Import & analyse on TDR {TDR} to bring it in."})
    reply = agent.respond(conv, "import the ICAR one", client=client, model=model)
    results = [json.loads(m["content"]) for m in conv["history"] if m["role"] == "tool"]
    assert "no tool called 'import_tender'" in results[1]["error"]
    assert results[2]["proposed"] is True and results[2]["files"] == 2
    assert reply["proposals"][0]["tdr"] == TDR and len(reply["proposals"][0]["files"]) == 2
    assert created == [] and client.downloads == [] and importer.status(TDR) is None


def test_propose_needs_a_tender_the_user_has_seen(conv):
    model = ScriptedModel({"tool_calls": [tool_call("propose_import", tdr_id="12345678")]}, {"content": "ok"})
    agent.respond(conv, "import 12345678", client=FakeClient(), model=model)
    result = json.loads(next(m for m in conv["history"] if m["role"] == "tool")["content"])
    assert "Search for or open this tender first" in result["error"]


def test_open_notice_by_row_of_the_latest_search(conv):
    client = FakeClient()
    model = ScriptedModel({"tool_calls": [tool_call("search_tenders", keywords="website development")]},
                          {"tool_calls": [tool_call("open_notice", row=1)]}, {"content": "EMD is in the document."})
    agent.respond(conv, "details of the first", client=client, model=model)
    result = json.loads([m for m in conv["history"] if m["role"] == "tool"][1]["content"])
    assert result["tdr"] == TDR and result["emd"] is None and [f["name"] for f in result["files"]][0].endswith(".pdf")
    assert client.notices == [TDR]


def test_budgets_stop_runaway_searching(conv, monkeypatch):
    monkeypatch.setenv("TENDER_CHAT_TD_BUDGET", "2")
    client = FakeClient()
    always_search = [{"tool_calls": [tool_call("search_tenders", keywords=f"word{i}")]} for i in range(agent.MAX_STEPS)]
    model = ScriptedModel(*always_search)
    reply = agent.respond(conv, "keep searching", client=client, model=model)
    assert len(client.searches) == 2  # the conversation budget
    assert model.seen[-1][1] is None  # the last step is forced to answer without tools
    assert len(model.seen) == agent.MAX_STEPS + 1
    assert reply["text"] == "Done."
    notes = [json.loads(m["content"]).get("note", "") for m in conv["history"] if m["role"] == "tool"]
    assert any("budget" in n for n in notes)


def test_model_failure_becomes_a_message(conv):
    def broken(messages, tools):
        raise RuntimeError("gateway down")
    reply = agent.respond(conv, "anything", client=FakeClient(), model=broken)
    assert reply["error"] and "gateway down" in reply["text"]


def test_conversations_belong_to_their_user(conv):
    with pytest.raises(FileNotFoundError):
        store.load("someone-else", conv["id"])
    assert store.listing("A. Evaluator")[0]["id"] == conv["id"]
    assert store.listing("someone-else") == []


# ---- API (signed in as the test user; see conftest) ----------------------------------------------------------------

@pytest.fixture()
def api(tmp_path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    monkeypatch.setenv("TENDER_DATA_DIR", str(tmp_path / "data"))
    fake = FakeClient()
    monkeypatch.setattr(chat_api, "get_td_client", lambda: fake)
    monkeypatch.setattr(chat_api, "spawn", lambda fn: fn())  # answer synchronously
    monkeypatch.setattr(importer, "_thread", lambda fn: fn())  # import synchronously
    processed: list[str] = []
    monkeypatch.setattr(jobs, "process", lambda job_id: processed.append(job_id))
    model = ScriptedModel()
    monkeypatch.setattr(chat_api, "call_model", model)
    with TestClient(app) as c:
        yield c, fake, model, processed


def _chat(c, model, *script):
    model.script.extend(script)
    conv = c.post("/api/tender-chat/conversations").json()["id"]
    return conv


def test_chat_api_round_trip_and_reload(api):
    c, fake, model, _ = api
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]},
                 {"content": f"TDR {TDR} looks right."})
    r = c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development, live only"})
    assert r.status_code == 202
    # "reload": a fresh read from disk has the whole turn
    got = c.get(f"/api/tender-chat/conversations/{conv}").json()
    assert got["running"] is False and [m["role"] for m in got["messages"]] == ["user", "assistant"]
    assert got["messages"][1]["cards"][0]["tdr"] == TDR and "history" not in got
    assert got["title"] == "website development, live only"
    assert c.get("/api/tender-chat/conversations").json()[0]["id"] == conv
    status = c.get("/api/tender-chat/status").json()
    assert status["model"] == "qwen3.8-27b" and status["daily_cap"] == 30 and status["web_search"] is False


def test_preview_only_for_tenders_shown_in_the_conversation(api):
    c, fake, model, _ = api
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]}, {"content": "ok"})
    assert c.post(f"/api/tender-chat/conversations/{conv}/preview", json={"tdr": TDR}).status_code == 403
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development"})
    r = c.post(f"/api/tender-chat/conversations/{conv}/preview", json={"tdr": TDR})
    assert r.status_code == 200 and len(r.json()["files"]) == 2 and r.json()["existing_job_id"] is None


def test_import_needs_the_users_click_and_is_deduped(api):
    c, fake, model, processed = api
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]},
                 {"tool_calls": [tool_call("propose_import", tdr_id=TDR)]}, {"content": "Press the button."})
    # a TDR the user has not been shown can't be imported
    assert c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR}).status_code == 403
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "import the ICAR website tender"})
    assert jobs.root().exists() is False or not any(jobs.root().iterdir())  # proposing created nothing
    r = c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR})
    assert r.status_code == 202, r.text
    record = c.get(f"/api/tender-chat/imports/{TDR}").json()
    assert record["state"] == "started" and record["files"] == 2
    job_id = record["job_id"]
    # the conversation carries the import state, so the card shows it after a reload
    assert c.get(f"/api/tender-chat/conversations/{conv}").json()["imports"][TDR] == {
        "state": "started", "job_id": job_id, "progress": "Analysis started", "error": None}
    assert processed == [job_id]  # the extraction was started automatically
    job = jobs.load(job_id)
    assert job.status == "queued" and {f.label for f in job.files} == {"unlabelled"}  # roles: app's own detection
    assert len(fake.downloads) == 2
    source = json.loads((jobs.job_dir(job_id) / "source.json").read_text())
    assert source["kind"] == "tenderdetail" and source["tdr"] == TDR and source["imported_by"] == "A. Evaluator"
    summary = next(j for j in c.get("/api/jobs").json() if j["job_id"] == job_id)
    assert summary["title"] == "Bids Are invited for Website Development Services"  # from the notice until the rubric
    assert summary["source"]["tdr"] == TDR and summary["desk"]["stage"] == "screening" \
        and summary["desk"]["audit_entries"] == 0  # shown as New in the pipeline
    # the same TDR again: refused, with the existing job to open instead
    again = c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR})
    assert again.status_code == 409 and again.json()["code"] == "DUPLICATE" and again.json()["job_id"] == job_id
    assert len(fake.downloads) == 2
    preview = c.post(f"/api/tender-chat/conversations/{conv}/preview", json={"tdr": TDR}).json()
    assert preview["existing_job_id"] == job_id


def test_a_deleted_job_can_be_imported_again(api):
    import shutil
    c, fake, model, processed = api
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]}, {"content": "ok"})
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development"})
    c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR})
    shutil.rmtree(jobs.job_dir(processed[0]))
    assert c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR}).status_code == 202


def test_daily_cap(api, monkeypatch):
    c, fake, model, _ = api
    monkeypatch.setenv("TENDERDETAIL_DAILY_CAP", "0")
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]}, {"content": "ok"})
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development"})
    r = c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR})
    assert r.status_code == 429 and r.json()["code"] == "DAILY_CAP" and fake.downloads == []


def test_a_failed_import_gives_back_the_quota_and_can_be_retried(api, monkeypatch):
    c, fake, model, _ = api
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]}, {"content": "ok"})
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development"})
    monkeypatch.setattr(fake, "download", lambda url, max_bytes: b"PK\x03\x04 not a real zip")
    assert c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR}).status_code == 202
    record = c.get(f"/api/tender-chat/imports/{TDR}").json()
    assert record["state"] == "failed" and "analysis can read" in record["error"]
    assert importer.imports_today() == 0
    assert c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR}).status_code == 202


def test_zip_and_spreadsheet_files(api, monkeypatch):
    import io
    import zipfile
    c, fake, model, processed = api
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("tender/RFP main.pdf", _pdf("Request for proposal", 2))
        z.writestr("tender/BOQ.xls", b"\xd0\xcf\x11\xe0 spreadsheet")
        z.writestr("../../escape.pdf", _pdf("Addendum", 1))
    zipped = buf.getvalue()
    monkeypatch.setattr(fake, "download", lambda url, max_bytes: zipped if "specification" in url else b"\xd0\xcf\x11\xe0xls")
    conv = _chat(c, model, {"tool_calls": [tool_call("search_tenders", keywords="website development")]}, {"content": "ok"})
    c.post(f"/api/tender-chat/conversations/{conv}/messages", json={"text": "website development"})
    c.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": TDR})
    job_id = processed[0]
    names = sorted(f.name for f in jobs.load(job_id).files)
    assert names == ["RFP main.pdf", "escape.pdf"]
    attachments = sorted(p.name for p in (jobs.job_dir(job_id) / "attachments").iterdir())
    assert "BOQ.xls" in attachments
    assert not (jobs.root().parent / "escape.pdf").exists()
