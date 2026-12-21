"""The LLMThing key stays in memory only, and LLMThing is the only AI backend in the code."""
from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from backend.app import settings as settings_module
from backend.app.credentials import CredentialError, check_base_url, resolve_llmthing_auth
from backend.app.rubric.gateway import Gateway, GatewayError
from rubric_helpers import TEST_KEY, make_settings

ROOT = Path(__file__).resolve().parents[2]


def _key_file(tmp_path: Path, mode: int = 0o600, **values) -> Path:
    path = tmp_path / "llmthing.json"
    path.write_text(json.dumps({"base_url": "https://llmthing.test/v1", "api_key": TEST_KEY, "app_id": "app-x", **values}))
    path.chmod(mode)
    return path


def test_env_key_overrides_and_key_file_is_the_default(tmp_path: Path):
    cfg = make_settings(llm_api_key="", llm_base_url="", llm_config_file=_key_file(tmp_path))
    auth = resolve_llmthing_auth(cfg)
    assert auth.mode == "app_key_file" and auth.base_url == "https://llmthing.test/v1"
    assert TEST_KEY not in repr(auth)
    env = resolve_llmthing_auth(replace(cfg, llm_api_key="env-key"))
    assert env.mode == "env_key" and env.api_key == "env-key"


def test_settings_read_key_file_path_from_env_and_never_show_the_key(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LLMTHING_CONFIG_FILE", str(tmp_path / "k.json"))
    monkeypatch.setenv("LLMTHING_API_KEY", TEST_KEY)
    s = settings_module.Settings.from_env()
    assert s.llm_config_file == tmp_path / "k.json"
    assert TEST_KEY not in repr(s) and TEST_KEY not in str(s)
    monkeypatch.setenv("LLMTHING_PROFILE", "prod")
    with pytest.raises(ValueError, match="no longer supported"):
        settings_module.Settings.from_env()


def test_insecure_or_broken_key_files_are_refused_without_echoing_the_key(tmp_path: Path):
    if os.name == "posix":
        with pytest.raises(CredentialError) as err:
            resolve_llmthing_auth(make_settings(llm_api_key="", llm_config_file=_key_file(tmp_path, 0o644)))
        assert err.value.code == "LLMTHING_CONFIG_INSECURE" and TEST_KEY not in str(err.value)
    bad = tmp_path / "bad.json"
    bad.write_text('{"api_key": ' + json.dumps(TEST_KEY))  # truncated JSON containing the key
    bad.chmod(0o600)
    with pytest.raises(CredentialError) as err:
        resolve_llmthing_auth(make_settings(llm_api_key="", llm_config_file=bad))
    assert TEST_KEY not in str(err.value)


def test_only_llmthing_hosts_may_receive_tender_text():
    assert check_base_url("https://llmthing.vanshraja.me") == "https://llmthing.vanshraja.me/v1"
    assert check_base_url("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080/v1"
    for url in ("https://api.example.com/v1", "https://user:pw@llmthing.test/v1", "ftp://llmthing.test", "https://llmthing.test/v1?k=1"):
        with pytest.raises(CredentialError):
            check_base_url(url)


def test_http_errors_never_contain_the_key():
    import httpx

    def handler(request):
        return httpx.Response(401, json={"error": {"code": "invalid_api_key", "message": "Invalid key."}})

    gw = Gateway(make_settings(), transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    with pytest.raises(GatewayError) as err:
        gw.chat(purpose="rubric_extract", model="gemma-4-26b-a4b", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert TEST_KEY not in str(err.value) and TEST_KEY not in json.dumps(gw.calls)
    assert gw.calls[0]["error_code"] == "invalid_api_key"


# ------------------------------------------------------------------ no other provider

FORBIDDEN = re.compile(
    r"\b(anthropic|claude|openai|gpt-[0-9a-z]|gemini|google[._-]?genai|generativelanguage|vertexai|bedrock|"
    r"azure[._-]?openai|mistralai|cohere|groq|together\.ai|deepseek|ollama|agy|litellm|langchain)\b",
    re.I,
)
SDKS = re.compile(r"^\s*(anthropic|openai|google-genai|google-generativeai|mistralai|cohere|groq|litellm|langchain\S*|ollama)\b",
                  re.I | re.M)


def _code_files():
    for base, patterns in ((ROOT / "backend" / "app", ("*.py",)), (ROOT / "frontend" / "src", ("*.js", "*.jsx", "*.css"))):
        for pattern in patterns:
            yield from sorted(base.rglob(pattern))
    yield from (ROOT / "backend").glob("requirements*.txt")
    yield ROOT / "frontend" / "package.json"


def test_no_other_ai_provider_backend_sdk_or_url_in_the_code():
    hits = []
    for path in _code_files():
        text = path.read_text(encoding="utf-8")
        for m in FORBIDDEN.finditer(text):
            hits.append(f"{path.relative_to(ROOT)}: {m.group(0)}")
        if path.name.startswith("requirements") and SDKS.search(text):
            hits.append(f"{path.relative_to(ROOT)}: provider SDK")
    assert hits == [], "Another AI provider/backend appeared: " + "; ".join(hits)


def test_every_model_called_is_an_llmthing_model_and_every_url_is_llmthing():
    allowed_models = {"gemma-4-26b-a4b", "qwen3.8-27b", "lightonocr-3-4b", "xiaomi-ocr-0"}
    for path in _code_files():
        text = path.read_text(encoding="utf-8")
        for url in re.findall(r"https?://[^\s\"'<>)]+", text):
            host = re.sub(r"^https?://", "", url).split("/")[0].split(":")[0]
            # tenderdetail.com / tenderfiles.com: the tender aggregator the chat searches (data, not an AI provider)
            assert "llmthing" in host or host in {"127.0.0.1", "localhost"} or host.endswith(
                ("reportlab.com", "vite.dev", "tenderdetail.com", "tenderfiles.com")), \
                f"{path.relative_to(ROOT)} references {url}"
    models = {settings_module.RUBRIC_MODEL, settings_module.OCR_MAIN_MODEL, settings_module.OCR_CHECK_MODEL,
              settings_module.PRIMARY_MODEL, settings_module.REVIEWER_MODEL, settings_module.SECOND_MODEL}
    assert models <= allowed_models
    assert "webworld" not in "".join(p.read_text() for p in _code_files())
