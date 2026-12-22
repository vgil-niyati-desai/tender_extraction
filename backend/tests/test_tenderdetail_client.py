"""TenderDetail parsing (saved, scrubbed HTML fixtures) and the client's session, cache and pacing. No network."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from backend.app.tenderdetail import client as td
from backend.app.tenderdetail.parse import file_url, parse_notice, parse_search, safe_filename, stated

FIX = Path(__file__).parent / "fixtures" / "tenderdetail"


def html(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_live_search_cards():
    found = parse_search(html("search_live.html"))
    assert found["total"] == 2 and len(found["rows"]) == 2
    assert found["controller"] == "RegisterUser" and found["token"] == "TEST-TOKEN"
    first = found["rows"][0]
    assert first == {
        "row": 1, "tdr": "59066887", "title": "Bids Are invited for Website Development Services",
        "authority": "Indian Council Of Agricultural Research", "status": "live", "location": "Lucknow,Uttar Pradesh",
        "city": "Lucknow", "state": "Uttar Pradesh", "tender_id": "GEM/2026/B/8398035", "value": None,
        "deadline": "Jan 15, 2027", "days_left": "25 Days Left"}


def test_closed_search_cards_have_values_and_states():
    found = parse_search(html("search_closed.html"))
    assert found["total"] == 630 and len(found["rows"]) == 12
    assert all(r["tdr"].isdigit() and r["title"] and r["authority"] for r in found["rows"])
    assert {r["status"] for r in found["rows"]} == {"closed"}
    assert found["rows"][0]["state"] == "Maharashtra" and found["rows"][0]["days_left"] == "Expired"
    assert [r["row"] for r in found["rows"]] == list(range(1, 13))


def test_empty_search():
    found = parse_search(html("search_empty.html"))
    assert found == {"total": 0, "rows": [], "controller": "RegisterUser", "token": "TEST-TOKEN"}


def test_notice_fields_and_files():
    notice = parse_notice(html("notice.html"))
    assert notice["tdr"] == "59066887"
    assert notice["authority"] == "Indian Council Of Agricultural Research"
    assert notice["title"] == "Bids Are invited for Website Development Services"
    assert (notice["city"], notice["state"]) == ("Lucknow", "Uttar Pradesh")
    assert notice["emd"] is None and notice["value"] is None  # "Ref. Document" = only in the tender document
    assert (notice["publish_date"], notice["deadline"], notice["opening_date"]) == ("16-12-2026", "15-01-2027", "16-01-2027")
    assert notice["source_url"] == "https://gem.gov.in/"
    assert [d["filename"] for d in notice["documents"]] == [
        "79466e24-7ad8-41b7-991a-02ebc0cbbe0f.pdf",
        "specification_2026-12-15-17-25-14_6315966a7bb4da56f4edf86bd0432dfa.pdf"]
    for d in notice["documents"]:
        assert d["url"].startswith("https://www.tenderfiles.com/") and "userid" not in d["url"]
        assert d["description"] == "Tender Documents"


def test_helpers():
    assert stated(" Ref. Document ") is None and stated("40.00 Lakh") == "40.00 Lakh"
    assert file_url("https://evil.example/x?FileName=a.pdf") is None
    assert file_url("/RegisterUser/DownloadDocument/1?userid=0&filepath=https%3A%2F%2Fwww.tenderfiles.com%2Fa.pdf") \
        == "https://www.tenderfiles.com/a.pdf"
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("a b<c>.pdf") == "a b_c_.pdf"


# ---- client (fake HTTP session) -----------------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, text="", status=200, url="https://www.tenderdetail.com/RegisterUser/Dashboard"):
        self.text, self.status_code, self.url = text, status, url


class FakeHTTP:
    """Answers like TenderDetail: MyPlan says whether the session works; searches return the fixtures."""

    def __init__(self, session_ok=True):
        self.session_ok = session_ok
        self.calls: list[tuple[str, str]] = []
        self.cookies = requests.cookies.RequestsCookieJar()
        self.cookies.set("ASP.NET_SessionId", "x", domain="www.tenderdetail.com", path="/")
        self.headers = {}

    def request(self, method, url, **kwargs):
        path = url.replace(td.BASE, "")
        self.calls.append((method, path))
        if path == "/RegisterUser/MyPlan":
            return FakeResponse(status=200 if self.session_ok else 302)
        if path == "/Account/LogOn" and method == "GET":
            return FakeResponse('<form action="/Account/LogOn"><input id="txtLogin" name="LoginID"/>'
                                '<input name="Password"/></form>')
        if path == "/Account/LogOn":
            self.session_ok = True
            return FakeResponse(url="https://www.tenderdetail.com/RegisterUser/Dashboard")
        if not self.session_ok:
            return FakeResponse('<input id="txtLogin">', url="https://www.tenderdetail.com/Account/LogOn")
        if "IndianTenderNotice" in path:
            return FakeResponse(html("notice.html"))
        keyword = (kwargs.get("data") or {}).get("keyword") or (kwargs.get("data") or {}).get("Keyword")
        if keyword == "59066887":
            return FakeResponse(html("search_live.html").replace('value="2"', 'value="1"'))
        return FakeResponse(html("search_closed.html" if "tendertype=3" in path else "search_live.html"))


@pytest.fixture()
def creds(tmp_path, monkeypatch):
    path = tmp_path / "creds.json"
    path.write_text(json.dumps({"user": "u", "password": "p"}))
    path.chmod(0o600)
    monkeypatch.setenv("TENDERDETAIL_CREDS", str(path))
    monkeypatch.setenv("TENDERDETAIL_SESSION_FILE", str(tmp_path / "session-app.json"))
    return path


def _client(tmp_path, http, clock=None):
    now = [1000.0]
    sleeps = []
    c = td.TenderDetailClient(tmp_path / "cache", http=http, sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
                              clock=clock or (lambda: now[0]), delay=1.5, cache_hours=24)
    return c, now, sleeps


def test_reuses_a_working_session_and_caches(tmp_path, creds):
    http = FakeHTTP(session_ok=True)
    c, now, sleeps = _client(tmp_path, http)
    first = c.search("website development")
    assert first["total"] == 2 and not first["cached"] and c.logins == 0
    assert http.calls[0] == ("GET", "/RegisterUser/MyPlan")
    n = len(http.calls)
    again = c.search("Website  Development")
    assert again["cached"] and len(http.calls) == n  # cached: no request at all
    now[0] += 25 * 3600
    c.search("website development")
    assert len(http.calls) > n  # the cache expired after 24 h
    assert sleeps and all(s <= 1.5 for s in sleeps)  # polite gap between requests


def test_signs_in_only_when_the_session_has_expired(tmp_path, creds):
    http = FakeHTTP(session_ok=False)
    c, _, _ = _client(tmp_path, http)
    c.search("core banking", status="closed", state="Maharashtra")
    assert c.logins == 1
    saved = json.loads((tmp_path / "session-app.json").read_text())
    assert saved and (tmp_path / "session-app.json").stat().st_mode & 0o077 == 0
    assert ("POST", "/registeruser/searchindiantender?tendertype=3") in http.calls


def test_signs_in_again_when_a_search_lands_on_the_login_page(tmp_path, creds):
    http = FakeHTTP(session_ok=True)
    c, _, _ = _client(tmp_path, http)
    c.ensure_session()
    http.session_ok = False  # expired between the check and the search
    assert c.search("website development")["total"] == 2
    assert c.logins == 1


def test_notice_by_tdr_searches_the_tdr_then_opens_it(tmp_path, creds):
    http = FakeHTTP()
    c, _, _ = _client(tmp_path, http)
    notice = c.notice("59066887")
    assert notice["tdr"] == "59066887" and len(notice["documents"]) == 2 and notice["card"]["status"] == "live"
    assert any("IndianTenderNotice" in p for _, p in http.calls)
    n = len(http.calls)
    assert c.notice("59066887")["cached"] and len(http.calls) == n
    assert c.card("59066887")["title"].startswith("Bids Are invited")
    with pytest.raises(td.TenderDetailError):
        c.notice("12; DROP")


def test_downloads_only_from_tenderfiles(tmp_path, creds):
    c, _, _ = _client(tmp_path, FakeHTTP())
    with pytest.raises(td.TenderDetailError) as error:
        c.download("https://example.com/file.pdf", 1000)
    assert error.value.code == "TD_BAD_URL"


def test_missing_credentials_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv("TENDERDETAIL_CREDS", str(tmp_path / "none.json"))
    monkeypatch.setenv("TENDERDETAIL_SESSION_FILE", str(tmp_path / "jar.json"))
    c, _, _ = _client(tmp_path, FakeHTTP(session_ok=False))
    with pytest.raises(td.TenderDetailError) as error:
        c.search("x")
    assert error.value.code == "TD_NOT_CONFIGURED"
