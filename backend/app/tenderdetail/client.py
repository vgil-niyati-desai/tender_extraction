"""TenderDetail client for the app (ported from the tender-search CLI: requests + BeautifulSoup).

- Signs in with ``~/.config/tenderdetail/creds.json`` only when the saved session no longer works, and keeps the
  app's own cookie jar in ``~/.config/tenderdetail/session-app.json`` (mode 600; JSON, never pickle, so a
  tampered file can't run code). Nothing of either file is logged or returned.
- One request at a time, with a polite gap between requests (``TENDERDETAIL_DELAY_SECONDS``, default 1.5 s).
  TenderDetail keeps the last search in the session, so a search and the notice opened from it run under one lock.
- Search and notice results are cached for ``TENDERDETAIL_CACHE_HOURS`` (24 h) in ``<data>/tenderdetail/cache``.
- Downloads go straight to tenderfiles.com (no account cookies), size-capped.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
from pathlib import Path
from typing import Any, Callable

import requests

from . import parse

logger = logging.getLogger(__name__)
BASE = "https://www.tenderdetail.com"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
STATUS_CODES = {"fresh": "1", "live": "2", "closed": "3"}
CONFIG_DIR = Path.home() / ".config" / "tenderdetail"
_LOCK = threading.RLock()


class TenderDetailError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def creds_path() -> Path:
    return Path(os.environ.get("TENDERDETAIL_CREDS", str(CONFIG_DIR / "creds.json"))).expanduser()


def jar_path() -> Path:
    return Path(os.environ.get("TENDERDETAIL_SESSION_FILE", str(CONFIG_DIR / "session-app.json"))).expanduser()


class TenderDetailClient:
    def __init__(self, cache_dir: Path, *, http: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time,
                 delay: float | None = None, cache_hours: float | None = None):
        self.cache_dir = cache_dir
        self._http = http
        self._sleep = sleep
        self._clock = clock
        self.delay = _env_float("TENDERDETAIL_DELAY_SECONDS", 1.5) if delay is None else delay
        self.cache_seconds = 3600 * (_env_float("TENDERDETAIL_CACHE_HOURS", 24) if cache_hours is None else cache_hours)
        self._last_request = 0.0
        self._checked_at = 0.0
        self.requests_made = 0
        self.logins = 0

    # ---- plumbing ---------------------------------------------------------------------------------------------
    def _pace(self) -> None:
        gap = self._last_request + self.delay - self._clock()
        if gap > 0:
            self._sleep(gap)
        self._last_request = self._clock()
        self.requests_made += 1

    def _session(self) -> requests.Session:
        if self._http is None:
            s = requests.Session()
            s.headers["User-Agent"] = UA
            try:
                for c in json.loads(jar_path().read_text(encoding="utf-8")):
                    s.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
            except (OSError, ValueError, KeyError, TypeError):
                pass
            self._http = s
        return self._http

    def _save_jar(self) -> None:
        path = jar_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        cookies = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                   for c in self._session().cookies]
        temp = path.with_name(f".{path.name}.tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(cookies, handle)
        os.replace(temp, path)

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        self._pace()
        kwargs.setdefault("timeout", 30)
        try:
            return self._session().request(method, BASE + path, **kwargs)
        except requests.RequestException as error:
            raise TenderDetailError("TD_NETWORK", f"TenderDetail could not be reached ({type(error).__name__}).") from error

    @staticmethod
    def _logged_out(response: requests.Response) -> bool:
        return "/Account/LogOn" in response.url or 'id="txtLogin"' in response.text

    def _login(self) -> None:
        path = creds_path()
        try:
            info = path.stat()
            if os.name == "posix" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise TenderDetailError("TD_CREDS_INSECURE", "The TenderDetail credentials file must be chmod 600.")
            creds = json.loads(path.read_text(encoding="utf-8"))
            user, password = creds["user"], creds["password"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise TenderDetailError("TD_NOT_CONFIGURED", "TenderDetail credentials are not set up on this server.") from error
        page = self._request("GET", "/Account/LogOn")
        soup = parse.BeautifulSoup(page.text, "html.parser")
        field = soup.find("input", id="txtLogin")
        form = field.find_parent("form") if field else None
        if form is None:
            raise TenderDetailError("TD_LOGIN_FAILED", "The TenderDetail sign-in form was not found.")
        data = {i.get("name"): i.get("value", "") for i in form.find_all("input") if i.get("name")}
        data["LoginID"], data["Password"] = user, password
        action = form.get("action") or "/Account/LogOn"
        r = self._request("POST", action if action.startswith("/") else "/Account/LogOn", data=data, timeout=25)
        if "Dashboard" not in r.url and "RegisterUser" not in r.url:
            raise TenderDetailError("TD_LOGIN_FAILED", "TenderDetail did not accept the saved sign-in.")
        self.logins += 1
        logger.info("TenderDetail: signed in (app session)")
        self._save_jar()
        self._checked_at = self._clock()

    def ensure_session(self, force_check: bool = False) -> None:
        """Reuse the saved session; check it at most every 15 minutes; sign in only when it has expired."""
        with _LOCK:
            if not force_check and self._checked_at and self._clock() - self._checked_at < 900:
                return
            if self._session().cookies:
                r = self._request("GET", "/RegisterUser/MyPlan", allow_redirects=False, timeout=20)
                if r.status_code == 200:
                    self._checked_at = self._clock()
                    return
            self._login()

    def _post_html(self, path: str, **kwargs: Any) -> requests.Response:
        """POST, signing in again once if TenderDetail says the session ended."""
        r = self._request("POST", path, **kwargs)
        if self._logged_out(r):
            self._login()
            r = self._request("POST", path, **kwargs)
        if r.status_code >= 400:
            raise TenderDetailError("TD_HTTP", f"TenderDetail answered HTTP {r.status_code}.")
        return r

    # ---- cache ------------------------------------------------------------------------------------------------
    def _cache_file(self, kind: str, key: Any) -> Path:
        digest = hashlib.sha256(json.dumps([kind, key], sort_keys=True).encode()).hexdigest()[:32]
        return self.cache_dir / f"{kind}-{digest}.json"

    def _cached(self, kind: str, key: Any) -> Any | None:
        try:
            entry = json.loads(self._cache_file(kind, key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if self._clock() - entry.get("at", 0) > self.cache_seconds:
            return None
        return entry.get("data")

    def _store(self, kind: str, key: Any, data: Any) -> None:
        path = self._cache_file(kind, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
        temp.write_text(json.dumps({"at": self._clock(), "data": data}, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)

    # ---- search / notice --------------------------------------------------------------------------------------
    def _search_html(self, keywords: str, status: str, state: str, page: int) -> str:
        code = STATUS_CODES[status]
        first = self._post_html("/RegisterUser/SearchIndianTender", data={"keyword": keywords})
        if code == "2" and not state and page == 1:
            return first.text
        token = parse.parse_search(first.text)["token"]
        payload = {"Keyword": keywords, "FilterWithinKeyword": "", "FilterNotInKeyword": "", "FilterState": state,
                   "TenderStatusType": code, "Page": str(page), "IsAdvanceSearchTenderNotice": "1",
                   "__RequestVerificationToken": token}
        return self._post_html(f"/registeruser/searchindiantender?tendertype={code}", data=payload).text

    def search(self, keywords: str, *, status: str = "live", state: str = "", page: int = 1) -> dict[str, Any]:
        """One results page: {keywords, status, state, page, total, rows, cached}."""
        keywords = parse.sq(keywords)[:120]
        state = parse.sq(state)[:60]
        status = status if status in STATUS_CODES else "live"
        page = max(1, min(int(page or 1), 50))
        key = [keywords.casefold(), status, state.casefold(), page]
        hit = self._cached("search", key)
        if hit is not None:
            return {**hit, "cached": True}
        with _LOCK:
            self.ensure_session()
            found = parse.parse_search(self._search_html(keywords, status, state, page))
        result = {"keywords": keywords, "status": status, "state": state, "page": page, "total": found["total"],
                  "rows": found["rows"]}
        self._store("search", key, result)
        for row in found["rows"]:
            if row.get("tdr"):
                self._store("card", row["tdr"], row)
        return {**result, "cached": False}

    def card(self, tdr: str) -> dict[str, Any] | None:
        """The search card last seen for a TDR (cache only)."""
        return self._cached("card", str(tdr))

    def notice(self, tdr: str) -> dict[str, Any]:
        """Full notice + file list for a TDR id: found by searching the TDR (live, then closed), then opened."""
        tdr = str(tdr).strip()
        if not re.fullmatch(r"\d{5,12}", tdr):
            raise TenderDetailError("TD_BAD_TDR", "A TDR id is a number of 5-12 digits.")
        hit = self._cached("notice", tdr)
        if hit is not None:
            return {**hit, "cached": True}
        with _LOCK:
            self.ensure_session()
            for status in ("live", "closed"):
                found = parse.parse_search(self._search_html(tdr, status, "", 1))
                row = next((r for r in found["rows"] if r.get("tdr") == tdr), None)
                if row is None:
                    continue
                r = self._post_html(f"/{found['controller']}/IndianTenderNotice",
                                    headers={"X-Requested-With": "XMLHttpRequest"},
                                    data={"RowNumber": str(row["row"]), "Total": str(found["total"] or 1),
                                          "QueryId": "0", "IsFavouriteList": "false", "IsAdvanceSearchNotice": "1"})
                info = parse.parse_notice(r.text)
                if info.get("tdr") and info["tdr"] != tdr:
                    raise TenderDetailError("TD_MISMATCH", "TenderDetail returned a different notice; try again.")
                info.update(tdr=tdr, status=row.get("status") or status, card=row)
                info["title"] = info.get("title") or row.get("title", "")
                self._store("notice", tdr, info)
                self._store("card", tdr, row)
                return {**info, "cached": False}
        raise TenderDetailError("TD_NOT_FOUND", f"TDR {tdr} was not found on TenderDetail.")

    # ---- downloads --------------------------------------------------------------------------------------------
    def download(self, url: str, max_bytes: int) -> bytes:
        if not parse.file_url(url):
            raise TenderDetailError("TD_BAD_URL", "Only tenderfiles.com documents are downloaded.")
        last = ""
        for attempt in range(3):
            self._pace()
            try:
                with requests.get(url, headers={"User-Agent": UA}, timeout=90, stream=True) as r:
                    if r.status_code == 200:
                        data = bytearray()
                        for chunk in r.iter_content(1024 * 256):
                            data.extend(chunk)
                            if len(data) > max_bytes:
                                raise TenderDetailError("TD_TOO_LARGE", f"larger than {max_bytes // (1024 * 1024)} MiB")
                        if data:
                            return bytes(data)
                        last = "empty file"
                    else:
                        last = f"HTTP {r.status_code}"
            except requests.RequestException as error:
                last = type(error).__name__
            self._sleep(1.5 * (attempt + 1))
        raise TenderDetailError("TD_DOWNLOAD_FAILED", f"download failed ({last})")


_client: TenderDetailClient | None = None
_client_lock = threading.Lock()


def get_client(cache_dir: Path) -> TenderDetailClient:
    global _client
    with _client_lock:
        if _client is None or _client.cache_dir != cache_dir:
            _client = TenderDetailClient(cache_dir)
        return _client
