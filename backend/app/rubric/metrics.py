"""Per-run speed and correction metrics (metrics.json): wall-clock seconds for every stage, per OCR page, per model
call and per validation step, plus counts. Telemetry (telemetry.json) is unchanged."""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

# seconds spent in normalise() during the current run (set by the pipeline; None = not measured)
NORMALISE_SECONDS: ContextVar[list[float] | None] = ContextVar("normalise_seconds", default=None)


def _by_section(calls: list[dict]) -> dict[str, float]:
    """Model seconds per section (calls run one after another, so this is the section's wall time)."""
    out: dict[str, float] = {}
    for c in calls:
        out[c["section"] or "all"] = round(out.get(c["section"] or "all", 0.0) + (c["seconds"] or 0), 3)
    return out


def _by_model(calls: list[dict]) -> dict[str, dict[str, float]]:
    """Calls and model seconds per model (calls of one model may overlap, so seconds can exceed wall time)."""
    out: dict[str, dict[str, float]] = {}
    for c in calls:
        e = out.setdefault(c.get("model") or "?", {"calls": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0})
        e["calls"] += 1
        e["seconds"] = round(e["seconds"] + (c.get("seconds") or 0), 3)
        e["tokens_in"] += c.get("tokens_in") or 0
        e["tokens_out"] += c.get("tokens_out") or 0
    return out


class Metrics:
    def __init__(self) -> None:
        self.started = time.time()
        self.stages: list[dict[str, Any]] = []
        self.files: list[dict[str, Any]] = []
        self.sections: dict[str, dict[str, Any]] = {}
        self.validation_passes: list[dict[str, float]] = []
        self.normalise: list[float] = []
        NORMALISE_SECONDS.set(self.normalise)

    @contextmanager
    def stage(self, name: str, **extra: Any) -> Iterator[dict[str, Any]]:
        entry = {"stage": name, **extra}
        t0 = time.perf_counter()
        try:
            yield entry
        finally:
            entry["seconds"] = round(time.perf_counter() - t0, 3)
            self.stages.append(entry)

    def summary(self, *, pages: list[dict], calls: list[dict], rubric: dict | None) -> dict[str, Any]:
        ocr = [p for p in pages if p.get("method") not in (None, "digital")]
        validation = (rubric or {}).get("validation") or {}
        retries = [c for c in calls if c.get("purpose") not in ("rubric_extract",) and str(c.get("purpose")).startswith("rubric_")]
        model_calls = [{
            "section": c.get("section"), "purpose": c.get("purpose"), "model": c.get("model"), "attempt": i + 1,
            "http_attempts": c.get("http_attempts"), "think": c.get("think"), "images": c.get("images", 0),
            "tokens_in": (c.get("usage") or {}).get("prompt_tokens"), "tokens_out": (c.get("usage") or {}).get("completion_tokens"),
            "reasoning_tokens": (c.get("usage") or {}).get("reasoning_tokens"),
            "seconds": c.get("duration_seconds"), "finish_reason": c.get("finish_reason"), "outcome": c.get("outcome"),
            "detail": c.get("detail"),
            "concurrency_wait_seconds": c.get("concurrency_wait_seconds", 0.0),
        } for i, c in enumerate(c for c in calls if str(c.get("purpose", "")).startswith("rubric_"))]
        ocr_calls = [c for c in calls if str(c.get("purpose", "")).startswith("ocr_")]
        corrections = dict(validation.get("corrections") or {})
        corrections["retries_fired"] = len(retries)
        val_steps: dict[str, float] = {}
        for p in self.validation_passes:
            for k, v in p.items():
                val_steps[k] = round(val_steps.get(k, 0.0) + v, 4)
        norm_seconds = self.normalise
        return {
            "total_seconds": round(time.time() - self.started, 3),
            "stages": self.stages,
            "files": self.files,
            "ocr_pages": [{"file": p.get("file"), "page": p.get("page"), "method": p.get("method"),
                           **{f"{k}_seconds": v for k, v in (p.get("timings") or {}).items()}} for p in ocr],
            "ocr_calls": {"count": len(ocr_calls), "seconds": round(sum(c.get("duration_seconds") or 0 for c in ocr_calls), 3)},
            "key_page_selection": self.sections,
            "model_calls": model_calls,
            "model_seconds": round(sum(c["seconds"] or 0 for c in model_calls), 3),
            "section_wall_seconds": _by_section(model_calls),
            "by_model": _by_model(model_calls),
            "phase_seconds": {e["stage"]: e["seconds"] for e in self.stages if not e.get("file")},
            "dropped_changes": [{"file": c.get("source_file"), "after": str(c.get("after"))[:80], "reason": c.get("drop_reason")}
                                for c in validation.get("dropped_changes") or []],
            "dropped_rows": validation.get("dropped_rows") or [],
            "validation_steps": val_steps,
            "validation_passes": len(self.validation_passes),
            "normalise_seconds": round(sum(norm_seconds), 4) if norm_seconds is not None else None,
            "counts": {
                "pages": len(pages), "ocr_pages": len(ocr),
                "pq_rows": len((rubric or {}).get("pq_criteria") or []),
                "tq_rows": len((rubric or {}).get("tq_criteria") or []),
                "corrigenda_changes": len((rubric or {}).get("corrigenda_changes") or []),
                "ambiguities": len((rubric or {}).get("ambiguities") or []),
                "warnings": len(validation.get("warnings") or []),
                "model_calls": len(model_calls), "ocr_calls": len(ocr_calls),
                "corrections": corrections,
                "confidence": {k: v for k, v in ((rubric or {}).get("confidence_summary") or {}).items()
                               if k not in ("review_items",)},
            },
        }
