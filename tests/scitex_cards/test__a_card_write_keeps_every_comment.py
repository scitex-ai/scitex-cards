#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A card write must not miss a comment that another host is just storing.

A card write reads the comment rows, deletes them and writes them again. A
comment committed between the read and the delete was gone for good. So no
comment may be committed while a card write is open: it waits, and stays.
"""

from __future__ import annotations

import os

import psycopg
import pytest

from scitex_cards import _store
from scitex_cards._db import open_db
from scitex_cards._mirror_rows import _write_card


@pytest.fixture
def open_write():
    """The card ``c1`` is being written, and the write is not committed yet."""
    card = _store.add_task(None, id="c1", title="t", assignee="a", created_by="a")
    conn = open_db(None)
    _write_card(conn, card)
    yield conn
    conn.close()


def _store_comment() -> None:
    """Another host stores a comment; it gives up after a short wait."""
    with psycopg.connect(os.environ["SCITEX_STORE_DSN"]) as other_host:
        other_host.execute("SET lock_timeout = '300ms'")
        other_host.execute(
            "INSERT INTO task_comments(task_id, seq, author, ts, text)"
            " VALUES ('c1', 0, 'bob', '2026-12-25T00:00:00Z', 'decision: go')"
        )


def _outcome_of_a_comment() -> str:
    try:
        _store_comment()
    except psycopg.errors.LockNotAvailable:
        return "had to wait"
    return "stored"


def test_a_comment_waits_while_the_card_is_written(open_write):
    # Arrange
    comment = _outcome_of_a_comment
    # Act
    outcome = comment()
    # Assert
    assert outcome == "had to wait"


def test_a_comment_that_no_card_text_knows_survives_the_next_write(open_write):
    # Arrange
    open_write.commit()
    _store_comment()
    # Act
    _store.update_task(None, "c1", note="changed")
    # Assert
    assert [c["text"] for c in _store.get_task(None, "c1")["comments"]] == [
        "decision: go"
    ]


# EOF
