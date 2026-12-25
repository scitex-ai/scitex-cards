#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Open one PostgreSQL connection: with time limits, and never quoting a password.

Without limits a dead network path holds the caller for good: the kernel waits
about two minutes for a connection and about fifteen for an unanswered write.
A limit that the address itself names (``?connect_timeout=...``) wins.

No statement limit is set here: a pooler in transaction mode refuses or drops
the ``options`` parameter that would carry it, and an extra ``SET`` would cost
every short connection one round trip.

No statement is prepared on the server either. The driver does that by itself
after a few repeats, and a prepared statement belongs to the server connection:
through a transaction pooler the next client finds it there and fails with
``DuplicatePreparedStatement``.
"""

from __future__ import annotations

import os
import re
from typing import Any, Final

#: libpq's own name for the limit; the user's value wins.
_PGCONNECT_TIMEOUT_ENV: Final[str] = "PGCONNECT_TIMEOUT"

#: libpq settings. ``tcp_user_timeout`` is in milliseconds, the others seconds.
TIME_LIMITS = {
    "connect_timeout": 10,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 30_000,
}

_WITHHELD = (
    "the driver's message is withheld, because the password in the address has "
    "characters that must be percent-encoded (such as / @ : ? # %)"
)

#: ``scheme://user:<password>@``. Greedy: an unencoded password may itself hold
#: ``/``, ``?`` or ``@``, so it ends at the LAST ``@``, not where a URL parser
#: would end it.
_URL_PASSWORD = re.compile(r"^(\w+:/{1,2}[^:/@?]*):(.*)@", re.DOTALL)
_CONNINFO_PASSWORD = re.compile(
    r"\bpassword\s*=\s*(?:'((?:[^'\\\\]|\\\\.)*)'|(\S+))", re.IGNORECASE
)


def without_password(dsn: str) -> str:
    """A URL without its password, also when that is not percent-encoded."""
    return _URL_PASSWORD.sub(r"\1@", dsn, count=1)


def _password(dsn: str) -> str:
    url = _URL_PASSWORD.match(dsn)
    if url:
        return url.group(2)
    in_query = "://" in dsn and re.search(r"[?&]password=([^&]*)", dsn)
    if in_query:
        return in_query.group(1)
    info = _CONNINFO_PASSWORD.search(dsn)
    return (info.group(1) or info.group(2) or "") if info else ""


def scrub(message: str, dsn: str) -> str:
    """A driver message without the password of ``dsn``, whole or in part."""
    from urllib.parse import unquote

    password = _password(dsn)
    if not password:
        return message
    if re.search(r"[/@:?#\[\]\s]|%(?![0-9A-Fa-f]{2})", password):
        # The driver cut the address inside the password, so its message can
        # quote any piece of it as a host, a port or a parameter.
        return _WITHHELD
    for secret in {password, unquote(password)}:
        message = message.replace(secret, "***")
    return message


def open_postgres(dsn: str, **kwargs: Any):
    """``psycopg.connect`` with :data:`TIME_LIMITS` and a clean error text."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    try:
        named = conninfo_to_dict(dsn)
        limits = {k: v for k, v in TIME_LIMITS.items() if k not in named}
        if os.environ.get(_PGCONNECT_TIMEOUT_ENV):
            limits.pop("connect_timeout", None)
        return psycopg.connect(dsn, **{"prepare_threshold": None, **limits, **kwargs})
    except psycopg.Error as exc:
        clean = scrub(str(exc), dsn)
        if clean == str(exc):
            raise
        failure = type(exc)(clean)
    # Outside the handler, so that no chained traceback shows the original.
    raise failure


__all__ = ["TIME_LIMITS", "open_postgres", "scrub", "without_password"]

# EOF
