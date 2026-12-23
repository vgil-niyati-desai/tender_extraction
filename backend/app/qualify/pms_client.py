"""Read-only PMS client: ``GET /agent/<read command>`` and nothing else.

PMS is the company's project/document system. This client can only read from it:

* the only HTTP method it ever builds is GET (``_send`` takes no method argument);
* the command must be in ``READ_COMMANDS`` (``research-add``, ``rfp-upload``, ``report``, ``decide`` and anything
  unknown are refused before any network access);
* the path is always ``/agent/<command>`` with the arguments as a query string.

Anything else raises :class:`PMSWriteRefused` (fail closed). The token is read from the PMS CLI config
(``~/.config/pms/cli.json``, keys ``url`` and ``token``; ``PMS_URL`` / ``PMS_TOKEN`` override) and is never logged,
cached or put in an error message.

Every response is cached on disk per run (``pms_cache/<command>__<args-hash>.json``), so a second run (or a
``--no-llm`` diagnostic run) can replay exactly the same PMS data with ``offline=True``. Calls are spaced to stay under
the PMS rate limit (120 requests/min).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

READ_COMMANDS = frozenset({
    "overview", "company", "projects", "project", "staff", "staff_stats", "person", "search", "doc",
    "page_tags", "tenders", "tender", "library", "whoami",
})
# Named explicitly so a test can prove they are refused; any command outside READ_COMMANDS is refused anyway.
WRITE_COMMANDS = frozenset({"research-add", "research_add", "rfp-upload", "rfp_upload", "report", "decide"})
CONFIG = Path(os.path.expanduser("~")) / ".config" / "pms" / "cli.json"
# Cloudflare answers python's default User-Agent with error 1010: use the PMS CLI's.
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
              "pms-cli/2")
_ARG = re.compile(r"^[a-z_]{1,20}$")
MAX_429_ATTEMPTS = 8


class PMSError(RuntimeError):
    pass


class PMSWriteRefused(PMSError):
    """Raised for anything that is not a GET of a whitelisted read command."""


def _load_config(path: Path) -> tuple[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    url = (os.environ.get("PMS_URL") or data.get("url") or "").rstrip("/")
    token = os.environ.get("PMS_TOKEN") or data.get("token") or ""
    return url, token


def check_read(command: str, args: dict[str, Any] | None = None, method: str = "GET") -> dict[str, str]:
    """Validate a request; return the cleaned query arguments. Raises PMSWriteRefused (fail closed)."""
    if str(method).upper() != "GET":
        raise PMSWriteRefused(f"PMS is read-only here: method {method!r} refused")
    if command in WRITE_COMMANDS or command not in READ_COMMANDS:
        raise PMSWriteRefused(f"PMS is read-only here: command {command!r} is not an allowed read command")
    clean: dict[str, str] = {}
    for key, value in (args or {}).items():
        if not _ARG.match(str(key)):
            raise PMSWriteRefused(f"PMS argument name {key!r} refused")
        if value is None or value == "":
            continue
        clean[str(key)] = str(value)
    return clean


class ReadOnlyPMS:
    def __init__(
        self,
        cache_dir: Path,
        *,
        offline: bool = False,
        replay_dirs: list[Path] | None = None,
        config_path: Path = CONFIG,
        transport: httpx.BaseTransport | None = None,
        min_interval: float = 0.6,  # 100 requests/min at most, under the 120/min limit
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.replay_dirs = [Path(p) for p in (replay_dirs or [])]
        self._config_path = config_path
        self._transport = transport
        self._http: httpx.Client | None = None
        self._min_interval = min_interval
        self._sleep = sleep
        self._last = 0.0
        self._lock = threading.Lock()
        self.stats = {"network_calls": 0, "cache_hits": 0, "replayed": 0, "errors": 0, "seconds": 0.0, "by_command": {}}

    # ---------------------------------------------------------------- plumbing

    def _client(self) -> httpx.Client:
        if self._http is None:
            url, token = _load_config(self._config_path)
            if not url or not token:
                raise PMSError("PMS is not configured: set url and token in ~/.config/pms/cli.json (or PMS_URL/PMS_TOKEN)")
            parts = urlsplit(url)
            local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
            if not (parts.scheme == "https" or local) or parts.username or parts.password:
                raise PMSError("PMS URL must be https (or a local http address) without credentials")
            self._http = httpx.Client(
                base_url=url,
                headers={"Authorization": "Bearer " + token, "User-Agent": USER_AGENT, "Accept": "application/json"},
                timeout=httpx.Timeout(120.0, connect=15.0),
                transport=self._transport,
                follow_redirects=False,  # a redirect could turn into something other than this GET
            )
        return self._http

    def close(self) -> None:
        if self._http is not None:
            self._http.close()

    @staticmethod
    def cache_name(command: str, args: dict[str, str]) -> str:
        key = json.dumps([command, sorted(args.items())], ensure_ascii=False)
        return f"{command}__{hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]}.json"

    def _send(self, command: str, args: dict[str, str]) -> Any:
        """The only network call in this module: a GET of /agent/<read command>."""
        check_read(command, args, "GET")
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
        client = self._client()
        for attempt in range(MAX_429_ATTEMPTS):
            try:
                response = client.get(f"/agent/{command}", params=args)
            except httpx.HTTPError as error:  # a timeout or lost connection is an unanswered question, never 'nothing found'
                if attempt == 0:
                    continue
                raise PMSError(f"PMS {command} did not answer ({type(error).__name__})") from error
            if response.status_code == 429 and attempt < MAX_429_ATTEMPTS - 1:
                # shared token, rate-limited per minute: honour Retry-After, else back off 15 s, 30 s, 60 s, ...
                try:
                    wait = float(response.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0.0
                self.stats["rate_limited"] = self.stats.get("rate_limited", 0) + 1
                self._sleep(min(max(wait, 15.0 * (2 ** min(attempt, 2))), 90.0))
                continue
            break
        if response.status_code == 401:
            raise PMSError("PMS token expired or revoked")
        if response.status_code >= 400:
            detail = response.text[:200].replace("\n", " ")
            raise PMSError(f"PMS {command} failed (HTTP {response.status_code}): {detail}")
        try:
            return response.json()
        except ValueError as error:
            raise PMSError(f"PMS {command} did not answer JSON") from error

    # ---------------------------------------------------------------- public

    def get(self, command: str, **args: Any) -> Any:
        clean = check_read(command, args, "GET")
        name = self.cache_name(command, clean)
        path = self.cache_dir / name
        by = self.stats["by_command"].setdefault(command, {"network": 0, "cached": 0})
        if path.is_file():
            self.stats["cache_hits"] += 1
            by["cached"] += 1
            return json.loads(path.read_text(encoding="utf-8"))["response"]
        for directory in self.replay_dirs:
            replay = directory / name
            if replay.is_file():
                data = json.loads(replay.read_text(encoding="utf-8"))
                path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                self.stats["replayed"] += 1
                by["cached"] += 1
                return data["response"]
        if self.offline:
            raise PMSError(f"offline: no cached PMS response for {command} {clean}")
        started = time.monotonic()
        try:
            response = self._send(command, clean)
        except PMSError:
            self.stats["errors"] += 1
            raise
        finally:
            self.stats["seconds"] += time.monotonic() - started
        self.stats["network_calls"] += 1
        by["network"] += 1
        path.write_text(json.dumps({"command": command, "args": clean, "fetched_at": time.time(), "response": response},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
        return response

    # Refuse every write-shaped entry point explicitly (fail closed even if someone adds a helper later).
    def post(self, *_: Any, **__: Any) -> Any:
        raise PMSWriteRefused("PMS is read-only here: POST refused")

    put = patch = delete = post

    def request(self, method: str, command: str, **args: Any) -> Any:
        if str(method).upper() != "GET":
            raise PMSWriteRefused(f"PMS is read-only here: method {method!r} refused")
        return self.get(command, **args)

    # ---------------------------------------------------------------- helpers

    def doc_pages(self, doc_id: str, pages: str | None = None, max_chars: int | None = 12000) -> tuple[dict, dict[int, str]]:
        """``doc`` → (document metadata, {page number: text}); pages may arrive as a dict or a list."""
        data = self.get("doc", id=doc_id, pages=pages, max_chars=max_chars)
        return data.get("document") or {}, pages_of(data)


def pages_of(data: dict) -> dict[int, str]:
    raw = data.get("pages") or {}
    out: dict[int, str] = {}
    if isinstance(raw, dict):
        items = raw.items()
    else:
        available = data.get("pages_available") or []
        items = []
        for i, entry in enumerate(raw):
            if isinstance(entry, dict):
                items.append((entry.get("page") or entry.get("page_number") or i + 1, entry.get("text") or ""))
            else:
                items.append((available[i] if i < len(available) else i + 1, entry))
    for key, text in items:
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(text, str) and not text.startswith("[cut: ask for this page"):
            out[number] = text
    return out
