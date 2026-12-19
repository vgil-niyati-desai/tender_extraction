"""LLMThing credential resolution (the only AI backend this application talks to).

Order: the ``LLMTHING_API_KEY`` environment override, else the dedicated app key file
(``~/.config/tender-extraction/llmthing.json`` by default, overridable with ``LLMTHING_CONFIG_FILE``;
keys ``base_url``, ``api_key``, ``app_id``). The LLMThing CLI profile (``~/.config/llmthing/config.toml``)
is deliberately never read: on these servers it holds an admin token.

The key is returned to the caller and held in memory only. It is never written to job files,
telemetry, cache keys or logs, and it never appears in an error message.
"""
from __future__ import annotations

import ipaddress
import json
import os
import stat
from dataclasses import dataclass
from urllib.parse import urlsplit

from .settings import DEFAULT_LLMTHING_BASE_URL, Settings


class CredentialError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LLMThingAuth:
    base_url: str
    api_key: str
    mode: str  # "env_key" | "app_key_file"

    def __repr__(self) -> str:  # never show the key
        return f"LLMThingAuth(base_url={self.base_url!r}, mode={self.mode!r})"


def _allowed_host(host: str) -> bool:
    """Only an LLMThing gateway (or a loopback address for a local LLMThing) may receive tender text."""
    host = (host or "").lower().rstrip(".")
    if "llmthing" in host or host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_base_url(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise CredentialError(
            "LLMTHING_INVALID_BASE_URL",
            "Configure an HTTP(S) LLMThing base URL without embedded credentials or query values.",
        )
    if not _allowed_host(parts.hostname):
        raise CredentialError(
            "LLMTHING_INVALID_BASE_URL",
            "The base URL must point at an LLMThing gateway; no other AI provider is supported.",
        )
    url = url.rstrip("/")
    return url if url.endswith("/v1") else url + "/v1"


def resolve_llmthing_auth(config: Settings) -> LLMThingAuth:
    if config.llm_api_key:
        return LLMThingAuth(
            check_base_url(config.llm_base_url or DEFAULT_LLMTHING_BASE_URL),
            config.llm_api_key.strip(),
            "env_key",
        )
    path = config.llm_config_file
    try:
        info = path.stat()
    except OSError as error:
        raise CredentialError(
            "LLMTHING_NOT_CONFIGURED",
            "Configure LLMTHING_API_KEY or the LLMThing app key file (LLMTHING_CONFIG_FILE).",
        ) from error
    if os.name == "posix" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise CredentialError(
            "LLMTHING_CONFIG_INSECURE",
            "The LLMThing app key file must be readable by its owner only (chmod 600).",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CredentialError(
            "LLMTHING_CONFIG_INVALID", "The LLMThing app key file could not be read as JSON."
        ) from error
    key = data.get("api_key") if isinstance(data, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise CredentialError(
            "LLMTHING_CONFIG_INVALID", "The LLMThing app key file has no api_key value."
        )
    file_url = data.get("base_url") if isinstance(data.get("base_url"), str) else ""
    return LLMThingAuth(
        check_base_url(config.llm_base_url or file_url or DEFAULT_LLMTHING_BASE_URL),
        key.strip(),
        "app_key_file",
    )
