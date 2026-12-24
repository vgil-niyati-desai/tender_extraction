"""The limits a contract term is compared with: one file, written by people. A limit that is missing, empty or malformed compares nothing."""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA = "risk-profile/1"
FILE = Path(__file__).with_name("risk_profile.json")


@dataclass(frozen=True)
class Limit:
    key: str
    value: float | bool
    unit: str
    label: str
    confirmed: bool  # False: a default nobody at VGIL has confirmed yet


@dataclass(frozen=True)
class Profile:
    version: str = ""
    limits: dict[str, Limit] = field(default_factory=dict)
    problems: tuple[str, ...] = ()


def _limit(key: str, raw: Any, today: date) -> Limit | None:
    if not isinstance(raw, dict):
        raise ValueError("is not an object")
    value, unit = raw.get("value"), raw.get("unit")
    if value is None:
        return None
    if unit == "yes/no":
        if not isinstance(value, bool):
            raise ValueError("must be true or false")
    elif not isinstance(unit, str) or not unit or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("must be a number that is not negative, with a unit")
    by, on = str(raw.get("confirmed_by") or "").strip(), raw.get("confirmed_on")
    day = date.fromisoformat(str(on)) if on else None
    return Limit(key, value, unit, str(raw.get("label") or key), bool(by) and day is not None and day <= today)


def load(path: Path | None = None, today: date | None = None) -> Profile:
    """Never raises: what cannot be used is named in ``problems`` and left out."""
    file = path or Path(os.environ.get("RISK_PROFILE") or FILE)
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
        if raw["schema"] != SCHEMA or not isinstance(raw["limits"], dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return Profile(problems=("The risk profile could not be read; a person compares every term.",))
    limits, problems = {}, []
    for key, entry in raw["limits"].items():
        try:
            if (got := _limit(key, entry, today or date.today())) is not None:
                limits[key] = got
        except ValueError as error:
            problems.append(f"Limit '{key}' {error}; it is not used.")
    return Profile(str(raw.get("version") or ""), limits, tuple(problems))
