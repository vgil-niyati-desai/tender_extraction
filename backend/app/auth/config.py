"""Auth settings, read from the environment when used (so tests can change them)."""
from __future__ import annotations

import os
from pathlib import Path

from .. import settings as settings_module

DEFAULT_ADMIN_FILE = Path.home() / ".config" / "tender-analysis" / "admin-login.env"
COOKIE_NAME = "td_session"
CSRF_HEADER = "x-csrf-token"


def data_dir() -> Path:
    """The app's data directory (the parent of the job root unless TENDER_DATA_DIR says otherwise)."""
    configured = os.environ.get("TENDER_DATA_DIR", "").strip()
    return Path(configured).expanduser().resolve() if configured else settings_module.settings.job_root.parent


def auth_dir() -> Path:
    return data_dir() / "auth"


def admin_file() -> Path:
    return Path(os.environ.get("TENDER_ADMIN_LOGIN_FILE", str(DEFAULT_ADMIN_FILE))).expanduser()


def cookie_secure() -> bool:
    """Secure cookies by default (production is HTTPS; browsers also accept them on http://localhost)."""
    return os.environ.get("TENDER_COOKIE_SECURE", "true").strip().casefold() not in {"0", "false", "no", "off"}


def _int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        return default
    return min(max(value, low), high)


def session_idle_hours() -> int:
    """A session ends after this many hours without a request (sliding)."""
    return _int("TENDER_SESSION_IDLE_HOURS", 12, 1, 24 * 14)


def session_max_days() -> int:
    """A session ends this many days after sign-in, whatever the activity."""
    return _int("TENDER_SESSION_MAX_DAYS", 7, 1, 90)


def max_failures() -> int:
    return _int("TENDER_LOGIN_MAX_FAILURES", 5, 1, 100)


def lockout_minutes() -> int:
    return _int("TENDER_LOGIN_LOCKOUT_MINUTES", 15, 1, 24 * 60)
