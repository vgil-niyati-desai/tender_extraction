"""A second, better reading of the papers' text beside PMS's own (optional).

``PQ_TEXT_DIR`` names a folder with one ``<document id>.json`` per paper: {"pages": {"1": text}, "doubtful": {"1":
[{"value", "other"}]}}. The text replaces PMS's for the pages it has; every other page stays as PMS gives it, and a
paper is never dropped. ``doubtful`` lists the figures, dates and numbers that neither a second reader and PMS's text
together nor the page's own arithmetic confirm: they are used, but never prove a Meets by themselves. Without the
folder nothing changes.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any


KEY = "_doubtful"  # where a paper's doubtful values stand in its metadata

PMS_PAGES = "_pms_pages"  # PMS's own text of the pages the better text replaced


def folder() -> Path | None:
    name = os.environ.get("PQ_TEXT_DIR") or ""
    return Path(name) if name and Path(name).is_dir() else None


def load(doc_id: str) -> dict[str, Any] | None:
    base = folder()
    path = base / f"{doc_id}.json" if base and re.fullmatch(r"[\w-]+", doc_id or "") else None
    if not path or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {"pages": {int(n): str(t) for n, t in data["pages"].items() if str(t).strip()},
                "doubtful": {int(n): v for n, v in (data.get("doubtful") or {}).items()}}
    except (OSError, ValueError, KeyError, AttributeError):
        return None  # an unreadable file is no text: PMS's stays


def overlay(doc_id: str, pages: dict[int, str]) -> tuple[dict[int, str], dict[int, list[dict[str, Any]]]]:
    """(the pages PMS gave, with the better text where there is one; the doubtful values of those pages)."""
    better = load(doc_id)
    if not better:
        return pages, {}
    out = {n: better["pages"].get(n, t) for n, t in pages.items()}
    return out, {n: better["doubtful"].get(n) or [] for n in out if n in better["pages"]}


def doubtful_in(quote: str, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The doubtful values that stand in the quote as whole numbers."""
    return [v for v in values or [] if v.get("value")
            and re.search(rf"(?<![\w.,]){re.escape(str(v['value']))}(?![\w]|[.,]\d)", quote or "")]
