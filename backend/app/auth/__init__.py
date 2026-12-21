"""App sign-in: one admin account for now (users store ready for more users and roles), cookie sessions, CSRF.

- ``passwords``  scrypt hashes (stdlib), constant-time checks
- ``users``      the users store (``<data>/auth/users.json``) and the admin bootstrap from ``admin-login.env``
- ``sessions``   server-side sessions (only a SHA-256 of each token is stored), CSRF tokens, login lockout
- ``guard``      the middleware: every ``/api/*`` route needs a session, except login, logout and health
- ``api``        ``/api/auth/login``, ``/api/auth/logout``, ``/api/auth/me``, ``/api/health``

Passwords and session tokens are never logged, printed or written in clear.
"""
