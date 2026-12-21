"""Job-level display text: generate display.json for a rubric job, read it back, and the post-extraction hook."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from ..rubric import jobs
from .generate import DISPLAY_FILE, ChatFn, generate_for_rubric_file, rubric_hash, write_display

logger = logging.getLogger(__name__)


def display_path(job_id: str) -> Path:
    return jobs.job_dir(job_id) / DISPLAY_FILE


def is_current(path: Path, rubric_path: Path) -> bool:
    """True when ``path`` holds display text written for the current bytes of ``rubric_path``."""
    try:
        stored = json.loads(path.read_text(encoding="utf-8")).get("source_hash")
    except (OSError, ValueError, AttributeError):
        return False
    return bool(stored) and rubric_path.is_file() and stored == rubric_hash(rubric_path)


def read_display(job_id: str) -> dict:
    """display.json with ``stale: true`` when rubric.json changed since it was written. FileNotFoundError if absent."""
    path = display_path(job_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise FileNotFoundError("display.json is not an object")
    rubric_path = jobs.job_dir(job_id) / "rubric.json"
    data["stale"] = not (rubric_path.is_file() and data.get("source_hash") == rubric_hash(rubric_path))
    return data


async def generate_for_job(job_id: str, *, model: str | None = None, force: bool = False, out: Path | None = None,
                           chat: ChatFn | None = None) -> dict | None:
    """Write display text for one job (to the job dir, or ``out/<id>.display.json``). None when skipped as current."""
    rubric_path = jobs.job_dir(job_id) / "rubric.json"
    if not rubric_path.is_file():
        raise FileNotFoundError(f"{job_id}: no rubric.json")
    target = out / f"{job_id}.display.json" if out else display_path(job_id)
    if not force and is_current(target, rubric_path):
        return None
    display = await generate_for_rubric_file(rubric_path, job_id, model=model, config=jobs.settings, chat=chat)
    if rubric_hash(rubric_path) != display["source_hash"]:
        logger.info("rubric.json of %s changed during display generation; written as stale", job_id)
    write_display(target, display)
    return display


def auto_enabled() -> bool:
    """TENDER_DISPLAY_AUTO=on|off (default on; off inside pytest unless set, so tests never call LLMThing)."""
    value = os.environ.get("TENDER_DISPLAY_AUTO", "").strip().casefold()
    if value in {"0", "off", "false", "no"}:
        return False
    if value in {"1", "on", "true", "yes"}:
        return True
    return "PYTEST_CURRENT_TEST" not in os.environ


def after_extraction(job_id: str) -> None:
    """Hook run after a job's extraction: generate display text when it produced a rubric. Never raises."""
    if not auto_enabled():
        return
    try:
        job = jobs.load(job_id)
        if job.status not in ("complete", "incomplete") or not (jobs.job_dir(job_id) / "rubric.json").is_file():
            return
        display = asyncio.run(generate_for_job(job_id, force=True))
        if display:
            logger.info("display text for %s: %s", job_id, display["stats"])
    except Exception:  # noqa: BLE001 - display text is optional; the job result stands
        logger.exception("display text generation failed for %s", job_id)
