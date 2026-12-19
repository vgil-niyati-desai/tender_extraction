from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

PRIMARY_MODEL = "gemma-4-26b-a4b"
REVIEWER_MODEL = "lightonocr-3-4b"


@dataclass(frozen=True)
class Settings:
    job_root: Path
    max_upload_bytes: int
    max_pages: int
    job_ttl_hours: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_reviewer_model: str
    llm_cli_profile: str
    llm_cli_config_path: Path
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
            llm_cli_profile=os.environ.get(
                "LLMTHING_PROFILE", os.environ.get("LLMTHING_CLI_PROFILE", "prod")
            ),
            llm_cli_config_path=Path(
                os.environ.get(
                    "LLMTHING_CONFIG",
                    str(Path.home() / ".config" / "llmthing" / "config.toml"),
                )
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
        )


settings = Settings.from_env()
