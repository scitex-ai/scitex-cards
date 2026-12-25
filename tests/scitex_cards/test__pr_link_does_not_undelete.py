#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adding a PR link to a done card must not undo another host's delete.

THE INTERLEAVING IS FORCED BY POSTGRESQL, not by timing. The "other host" is a
second connection that has changed the row and not committed. Our writer reads
the old row, then waits for the row lock at its write. The other side commits
only after the server reports that wait, so the write always meets the change.
"""

from __future__ import annotations

import os
import threading
import time

import psycopg
import pytest
from conftest import seed_db_from_doc

from scitex_cards import _db
from scitex_cards._mirror_rows import _write_card
from scitex_cards._model import load_tasks
from scitex_cards._store import TaskNotFoundError
from scitex_cards._store_lifecycle import complete_task

_URL = "https://github.com/o/r/pull/1"
_DONE = {
    "id": "c",
    "title": "C",
    "status": "done",
    "_log_meta": {"completed_at": "2026-08-01T00:00:00Z", "completed_by": "a"},
}


def _wait_until_blocked(dsn, holder_pid):
    """Return when some session of this server waits for ``holder_pid``."""
    end = time.monotonic() + 60
    with psycopg.connect(dsn, autocommit=True) as conn:
        while time.monotonic() < end:
            row = conn.execute(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE %s = ANY(pg_blocking_pids(pid))",
                (holder_pid,),
            ).fetchone()
            if row[0]:
                return
            time.sleep(0.05)
    raise AssertionError("the writer never reached the row lock")


def _link_while_another_host_writes(other_card):
    """Add the link while a second connection holds ``other_card`` uncommitted."""
    dsn = os.environ["SCITEX_STORE_DSN"]
    seed_db_from_doc({"tasks": [_DONE]}, dsn)
    raised = []

    def _add_link():
        try:
            complete_task(None, "c", by="us", pr_url=_URL)
        except Exception as exc:  # noqa: BLE001 - handed to the test
            raised.append(exc)

    other = _db.connect(dsn)
    try:
        _write_card(other, other_card)
        pid = other.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
        ours = threading.Thread(target=_add_link)
        ours.start()
        _wait_until_blocked(dsn, pid)
        other.commit()
        ours.join(timeout=60)
    finally:
        other.close()
    store = os.environ["SCITEX_CARDS_TASKS_YAML_SHARED"]
    row = next(t for t in load_tasks(store) if t["id"] == "c")
    return row, raised


@pytest.fixture
def after_delete(postgres_dsn):
    """The outcome when the other host deletes the card."""
    return _link_while_another_host_writes(
        {
            **_DONE,
            "status": "cancelled",
            "_log_meta": {"deleted_at": "2026-12-25T00:00:00Z", "deleted_by": "b"},
        }
    )


def test_the_deleted_card_stays_deleted(after_delete):
    # Arrange
    row, _ = after_delete
    # Act
    meta = row["_log_meta"]
    # Assert
    assert (row["status"], "deleted_at" in meta) == ("cancelled", True)


def test_the_caller_is_told_that_the_card_is_gone(after_delete):
    # Arrange
    _, raised = after_delete
    # Act
    kinds = [type(exc) for exc in raised]
    # Assert
    assert kinds == [TaskNotFoundError]


def test_the_link_joins_another_hosts_change_of_the_same_card(postgres_dsn):
    # Arrange
    other = {**_DONE, "note": "written by another host"}
    # Act
    row, _ = _link_while_another_host_writes(other)
    # Assert
    assert (row.get("note"), row.get("pr_url")) == (other["note"], _URL)
