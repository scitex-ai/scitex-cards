#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Connections have time limits, and an error never quotes the password."""

from __future__ import annotations

import os
import socket
import threading
import time

import psycopg
import pytest

from scitex_cards._backend_connect import connect
from scitex_cards._inbox_postgres import InboxUnavailableError
from scitex_cards._inbox_postgres import _connect as connect_inbox
from scitex_cards._store_url import describe_store_target

#: The part after the special character is what the driver takes for a host,
#: a port or a database, and quotes.
_ADDRESSES = {
    "slash": "postgresql://u:12/hush@127.0.0.1:1/db",
    "at": "postgresql://u:ab@hush@127.0.0.1:1/db",
    "question": "postgresql://u:12?hush@127.0.0.1:1/db",
    "hash": "postgresql://u:12#hush@127.0.0.1:1/db",
    "percent": "postgresql://u:%zhush@127.0.0.1:1/db",
    "colon": "postgresql://u:x:hush@127.0.0.1:1/db",
}


@pytest.fixture
def silent_server():
    """A server that accepts the connection and never answers."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


def _error_of(open_it, dsn: str) -> str:
    try:
        open_it(dsn)
    except (psycopg.Error, InboxUnavailableError) as exc:
        return f"{exc} / {exc.__context__}"
    return "no error, but hush"


@pytest.mark.parametrize("dsn", _ADDRESSES.values(), ids=_ADDRESSES)
@pytest.mark.parametrize("open_it", [connect, connect_inbox])
def test_an_error_does_not_quote_the_password(open_it, dsn):
    # Arrange
    address = dsn
    # Act
    message = _error_of(open_it, address)
    # Assert
    assert "hush" not in message


@pytest.mark.parametrize("dsn", _ADDRESSES.values(), ids=_ADDRESSES)
def test_a_described_address_has_no_password(dsn):
    # Arrange
    address = dsn
    # Act
    text = describe_store_target(address)
    # Assert
    assert text == "postgresql://u@127.0.0.1:1/db"


@pytest.mark.parametrize("open_it", [connect, connect_inbox])
def test_a_connection_has_a_network_time_limit(open_it):
    # Arrange
    dsn = os.environ["SCITEX_STORE_DSN"]
    # Act
    conn = open_it(dsn)
    limits = getattr(conn, "raw", conn).info.get_parameters()
    conn.close()
    # Assert
    assert limits.get("tcp_user_timeout") == "30000"


@pytest.mark.parametrize("open_it", [connect, connect_inbox])
def test_a_repeated_query_leaves_no_prepared_statement_on_the_server(open_it):
    # Arrange -- through a transaction pooler the next client would find it.
    conn = open_it(os.environ["SCITEX_STORE_DSN"])
    try:
        # Act
        for _ in range(10):
            conn.execute("SELECT 1")
        left = conn.execute("SELECT name FROM pg_prepared_statements").fetchall()
    finally:
        conn.close()
    # Assert
    assert left == []


def test_a_limit_named_in_the_address_wins(silent_server):
    # Arrange
    dsn = f"postgresql://u@127.0.0.1:{silent_server}/db?connect_timeout=2"
    start = time.monotonic()
    # Act
    _error_of(connect, dsn)
    # Assert
    assert time.monotonic() - start < 8


def test_a_server_that_never_answers_does_not_hold_the_caller(silent_server):
    # Arrange
    dsn = f"postgresql://u@127.0.0.1:{silent_server}/db"
    caller = threading.Thread(target=_error_of, args=(connect, dsn), daemon=True)
    # Act
    caller.start()
    caller.join(timeout=20)
    # Assert
    assert not caller.is_alive()


# EOF
