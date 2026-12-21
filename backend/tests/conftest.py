"""Shared test setup.

Every API route needs a signed-in session. Tests written before sign-in existed run as a signed-in test user (the
guard's check is replaced); tests marked ``real_auth`` (tests of sign-in itself) run the real guard.
"""
from __future__ import annotations

import pytest

from backend.app.auth import guard
from backend.app.auth.users import User

TEST_USER = User("A. Evaluator", "admin")


def pytest_configure(config):
    config.addinivalue_line("markers", "real_auth: run with the real sign-in guard")


@pytest.fixture(autouse=True)
def _signed_in(request, monkeypatch, tmp_path_factory):
    # Keep app data (users, sessions, chat, TenderDetail cache) out of the real data directory.
    monkeypatch.setenv("TENDER_DATA_DIR", str(tmp_path_factory.mktemp("appdata")))
    monkeypatch.setenv("TENDER_ADMIN_LOGIN_FILE", str(tmp_path_factory.mktemp("noadmin") / "missing.env"))
    if request.node.get_closest_marker("real_auth"):
        return

    def check(req):
        req.state.user = TEST_USER
        req.state.session = None
        return None

    monkeypatch.setattr(guard, "check", check)
