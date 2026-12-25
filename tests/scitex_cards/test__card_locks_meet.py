#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Two writers of one card ask for the same lock, and in the same order."""

from __future__ import annotations

import contextlib
import threading
import time

import psycopg
import pytest

from scitex_cards._db import connect, open_db
from scitex_cards._db_mirror import mirror_doc_incremental
from scitex_cards._store_card_lock import _KEY
from scitex_cards._store_target import resolve_store_target


@pytest.fixture
def two_connections():
    """Two open connections to this test's store."""
    target = resolve_store_target(None)
    open_db(target).close()
    with contextlib.closing(connect(target)) as one:
        with contextlib.closing(connect(target)) as two:
            yield one, two


def test_the_lock_is_the_same_when_a_pooler_hands_on_another_search_path(
    two_connections,
):
    # Arrange -- a session setting that somebody else left on the server
    # connection: another schema comes first, `tasks` is still the same table.
    plain, inherited = two_connections
    schema = plain.fetchone("SELECT current_schema() AS name")["name"]
    inherited.execute("CREATE SCHEMA " + schema + "_front")
    inherited.execute(f"SET search_path TO {schema}_front, {schema}")
    ask = "SELECT " + _KEY.format("'card:c1'") + " AS key"
    # Act
    keys = {conn.fetchone(ask)["key"] for conn in two_connections}
    inherited.rollback()
    # Assert
    assert len(keys) == 1


def _doc(order: str, title: str) -> dict:
    return {
        "tasks": [
            {"id": i, "title": title, "status": "deferred", "assignee": "alice"}
            for i in order
        ]
    }


def _wait_until_both_wait(observer, pids: list[int]) -> None:
    waiting = (
        "SELECT count(*) AS n FROM pg_stat_activity "
        "WHERE pid = ANY(?) AND wait_event_type = 'Lock'"
    )
    deadline = time.monotonic() + 20
    while observer.fetchone(waiting, (pids,))["n"] < 2:
        observer.rollback()
        assert time.monotonic() < deadline, "the two writers never waited"
        time.sleep(0.02)
    observer.rollback()


def test_two_boards_in_opposite_order_do_not_deadlock(two_connections):
    # Arrange -- a third writer holds the middle card, so that both writers are
    # certainly under way before either can finish.
    target = resolve_store_target(None)
    mirror_doc_incremental(_doc("amz", "old"), target)
    failures: list[str] = []

    def save(conn, order: str) -> None:
        try:
            mirror_doc_incremental(_doc(order, order), target, conn=conn)
        except psycopg.Error as exc:
            failures.append(type(exc).__name__)

    writers = [
        threading.Thread(target=save, args=(conn, order))
        for conn, order in zip(two_connections, ("amz", "zma"))
    ]
    pids = [conn.raw.info.backend_pid for conn in two_connections]
    # Act
    with contextlib.closing(connect(target)) as holder:
        with contextlib.closing(connect(target)) as observer:
            holder.execute("SELECT id FROM tasks WHERE id = 'm' FOR UPDATE")
            for writer in writers:
                writer.start()
            _wait_until_both_wait(observer, pids)
            holder.rollback()
            for writer in writers:
                writer.join(timeout=60)
    # Assert
    assert failures == []


# EOF
