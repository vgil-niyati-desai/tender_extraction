from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

PRIMARY_MODEL = "gemma-4-26b-a4b"
REVIEWER_MODEL = "lightonocr-3-4b"
# Rubric pipeline (default flow). Every AI call goes to LLMThing; nothing else is supported.
RUBRIC_MODEL = os.environ.get("RUBRIC_MODEL_OVERRIDE", "gemma-4-26b-a4b")
# Hybrid routing: fast MoE (RUBRIC_MODEL) handles file_roles/details/tq/harvest_classify;
# dense 27B (RUBRIC_STRONG_MODEL) handles pq/amendments/harvest_extract/verify/consolidate/fact_enrich.
RUBRIC_STRONG_MODEL = os.environ.get("RUBRIC_MODEL_OVERRIDE") or os.environ.get("RUBRIC_STRONG_MODEL", "qwen3.8-27b")
# C5: the cross-model second opinion (a different model family from the extractor)
SECOND_MODEL = "qwen3.8-27b"
OCR_MAIN_MODEL = "lightonocr-3-4b"
OCR_CHECK_MODEL = "xiaomi-ocr-0"
DEFAULT_LLMTHING_BASE_URL = "https://llmthing.vanshraja.me/v1"
DEFAULT_CONFIG_FILE = Path.home() / ".config" / "tender-extraction" / "llmthing.json"
# A generic client name: the gateway sits behind Cloudflare, which rejects Python's default User-Agent.
USER_AGENT = "tender-extraction/0.2 (local tender rubric pipeline)"


def _bool_env(name: str, default: str) -> bool:
    value = os.environ.get(name, default).strip().casefold()
    if value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError(f"{name} must be a boolean value.")
    return value in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    job_root: Path
    max_upload_bytes: int
    max_pages: int
    job_ttl_hours: int
    llm_base_url: str
    # Env override only; the app key file is read when a client is built. Never shown in repr.
    llm_api_key: str = field(repr=False)
    llm_model: str
    llm_reviewer_model: str
    llm_config_file: Path
    llm_timeout_seconds: float
    llm_max_wait_seconds: float
    llm_max_retries: int
    llm_max_concurrent_requests: int
    llm_think: bool
    analysis_input_fraction: float
    analysis_min_input_tokens: int
    analysis_overlap_pages: int
    analysis_max_output_tokens: int
    report_context_fraction: float
    page_image_max_side: int
    page_tile_max_side: int
    page_tile_fallback_max_side: int
    legacy_reports_enabled: bool = False
    rubric_context_tokens: int = 131072
    rubric_max_tokens: int = 14000
    rubric_retry_max_tokens: int = 12000
    ocr_max_tokens: int = 4096
    # Bake-off options (defaults = the PR #1 configuration)
    rubric_first_think: bool = False  # RUBRIC_FIRST_THINK: thinking on the first extraction call
    rubric_mode: str = "sectioned"  # RUBRIC_MODE: single (one iTES call) | sectioned (details / pq / tq calls)
    rubric_tq_images: bool = True  # RUBRIC_TQ_IMAGES: send <= 4 technical-table page images (gateway limit) with the tq section
    rubric_file_roles: bool = True  # RUBRIC_FILE_ROLES: one focused question for every non-base file's role (Stage C2)
    rubric_staff: bool = True  # RUBRIC_STAFF: read what the tender asks about the bidder's people (block staff_requirements)
    rubric_commercial_financial: bool = True  # RUBRIC_COMMERCIAL_FINANCIAL: contract terms and price form, a pass after the finished rubric
    rubric_harvest: bool = True  # RUBRIC_HARVEST: harvest eligibility from every requirement-bearing clause (Stage C)
    rubric_second_opinion: bool = False  # RUBRIC_SECOND_OPINION: a second model checks the deciding items (C5, off)
    rubric_max_inflight: int = 6  # RUBRIC_MAX_INFLIGHT: this process's in-flight LLMThing requests (rubric pipeline)
    rubric_repair: bool = False  # RUBRIC_REPAIR: one focused follow-up call per section with a source-shown gap

    def __post_init__(self) -> None:
        if self.llm_timeout_seconds <= 0 or self.llm_max_wait_seconds <= 0:
            raise ValueError("LLMTHING timeouts must be positive.")
        if not 0 <= self.llm_max_retries <= 10:
            raise ValueError("LLMTHING_MAX_RETRIES must be between 0 and 10.")
        if not 1 <= self.llm_max_concurrent_requests <= 8:
            raise ValueError("LLMTHING_MAX_CONCURRENT_REQUESTS must be between 1 and 8.")
        if not 0 < self.analysis_input_fraction <= 0.8:
            raise ValueError("LLMTHING_ANALYSIS_INPUT_FRACTION must be in (0, 0.8].")
        if self.analysis_min_input_tokens < 1:
            raise ValueError("LLMTHING_ANALYSIS_MIN_INPUT_TOKENS must be positive.")
        if not 0 <= self.analysis_overlap_pages <= 5:
            raise ValueError("LLMTHING_ANALYSIS_OVERLAP_PAGES must be between 0 and 5.")
        if self.analysis_max_output_tokens < 256:
            raise ValueError("LLMTHING_MAX_OUTPUT_TOKENS must be at least 256.")
        if not 0.1 <= self.report_context_fraction <= 0.8:
            raise ValueError("LLMTHING_REPORT_CONTEXT_FRACTION must be between 0.1 and 0.8.")
        if min(
            self.page_image_max_side,
            self.page_tile_max_side,
            self.page_tile_fallback_max_side,
        ) < 300:
            raise ValueError("Tender page image dimensions must be at least 300 pixels.")
        if not 8192 <= self.rubric_context_tokens <= 1_000_000:
            raise ValueError("TENDER_RUBRIC_CONTEXT_TOKENS must be between 8192 and 1000000.")
        if not 1 <= self.rubric_max_inflight <= 16:
            raise ValueError("RUBRIC_MAX_INFLIGHT must be between 1 and 16.")
        if self.rubric_mode not in {"single", "sectioned"}:
            raise ValueError("RUBRIC_MODE must be single or sectioned.")
        if not 1024 <= self.rubric_retry_max_tokens <= self.rubric_max_tokens:
            raise ValueError("Rubric output limits must satisfy 1024 <= retry <= first call.")

    @classmethod
    def from_env(cls) -> "Settings":
        fixed_model_settings = {
            "LLMTHING_PRIMARY_MODEL": PRIMARY_MODEL,
            "LLMTHING_MODEL": PRIMARY_MODEL,
            "LLMTHING_REVIEWER_MODEL": REVIEWER_MODEL,
        }
        for name, expected in fixed_model_settings.items():
            configured = os.environ.get(name)
            if configured and configured != expected:
                raise ValueError(
                    f"{name} is fixed to {expected}; remove the conflicting override."
                )
        think_value = os.environ.get("LLMTHING_THINK", "true").strip().casefold()
        if think_value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ValueError("LLMTHING_THINK must be a boolean value.")
        if os.environ.get("LLMTHING_PROFILE") or os.environ.get("LLMTHING_CONFIG"):
            # The CLI profile token is an admin credential on these servers; it is never read.
            raise ValueError(
                "LLMTHING_PROFILE / LLMTHING_CONFIG (CLI profile) are no longer supported; "
                "use LLMTHING_API_KEY or the app key file (LLMTHING_CONFIG_FILE)."
            )
        default_job_root = Path(tempfile.gettempdir()) / "tender-analysis-poc" / "jobs"
        return cls(
            job_root=Path(os.environ.get("TENDER_JOB_ROOT", str(default_job_root))).resolve(),
            max_upload_bytes=int(os.environ.get("TENDER_MAX_UPLOAD_BYTES", 50 * 1024 * 1024)),
            max_pages=int(os.environ.get("TENDER_MAX_PAGES", 300)),
            job_ttl_hours=int(os.environ.get("TENDER_JOB_TTL_HOURS", 24)),
            llm_base_url=os.environ.get(
                "LLMTHING_BASE_URL", ""
            ).rstrip("/"),
            llm_api_key=os.environ.get("LLMTHING_API_KEY", ""),
            llm_model=PRIMARY_MODEL,
            llm_reviewer_model=REVIEWER_MODEL,
            llm_config_file=Path(
                os.environ.get("LLMTHING_CONFIG_FILE", str(DEFAULT_CONFIG_FILE))
            ).expanduser(),
            llm_timeout_seconds=float(os.environ.get("LLMTHING_TIMEOUT_SECONDS", "600")),
            llm_max_wait_seconds=float(os.environ.get("LLMTHING_MAX_WAIT_SECONDS", "900")),
            llm_max_retries=int(os.environ.get("LLMTHING_MAX_RETRIES", "3")),
            llm_max_concurrent_requests=int(
                os.environ.get("LLMTHING_MAX_CONCURRENT_REQUESTS", "2")
            ),
            llm_think=think_value in {"1", "true", "yes", "on"},
            analysis_input_fraction=float(
                os.environ.get("LLMTHING_ANALYSIS_INPUT_FRACTION", "0.55")
            ),
            analysis_min_input_tokens=int(
                os.environ.get("LLMTHING_ANALYSIS_MIN_INPUT_TOKENS", "1200")
            ),
            analysis_overlap_pages=int(
                os.environ.get("LLMTHING_ANALYSIS_OVERLAP_PAGES", "1")
            ),
            analysis_max_output_tokens=int(
                os.environ.get("LLMTHING_MAX_OUTPUT_TOKENS", "6000")
            ),
            report_context_fraction=float(
                os.environ.get("LLMTHING_REPORT_CONTEXT_FRACTION", "0.45")
            ),
            page_image_max_side=int(os.environ.get("TENDER_PAGE_IMAGE_MAX_SIDE", "1800")),
            page_tile_max_side=int(os.environ.get("TENDER_PAGE_TILE_MAX_SIDE", "1400")),
            page_tile_fallback_max_side=int(
                os.environ.get("TENDER_PAGE_TILE_FALLBACK_MAX_SIDE", "900")
            ),
            legacy_reports_enabled=_bool_env("TENDER_LEGACY_REPORTS", "false"),
            rubric_context_tokens=int(os.environ.get("TENDER_RUBRIC_CONTEXT_TOKENS", "131072")),
            rubric_max_tokens=int(os.environ.get("TENDER_RUBRIC_MAX_TOKENS", "14000")),
            rubric_retry_max_tokens=int(os.environ.get("TENDER_RUBRIC_RETRY_MAX_TOKENS", "12000")),
            rubric_first_think=_bool_env("RUBRIC_FIRST_THINK", "off"),
            rubric_mode=os.environ.get("RUBRIC_MODE", "sectioned").strip().lower(),
            rubric_tq_images=_bool_env("RUBRIC_TQ_IMAGES", "on"),
            rubric_repair=_bool_env("RUBRIC_REPAIR", "off"),
            rubric_max_inflight=int(os.environ.get("RUBRIC_MAX_INFLIGHT", "6")),
            rubric_staff=_bool_env("RUBRIC_STAFF", "on"),
            rubric_commercial_financial=_bool_env("RUBRIC_COMMERCIAL_FINANCIAL", "on"),
            rubric_harvest=_bool_env("RUBRIC_HARVEST", "on"),
            rubric_file_roles=_bool_env("RUBRIC_FILE_ROLES", "on"),
            rubric_second_opinion=_bool_env("RUBRIC_SECOND_OPINION", "off"),
        )


settings = Settings.from_env()
