#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One direct message must never stop the recipient from reading its inbox.

The delivery ledger names the recipient by NAME, the inbox row by its KEY (the
``u_*`` id once the agent is registered). Comparing the two refused every poll
of a registered agent that had received a direct message, and with ``ack=True``
the rows were already marked as seen when the refusal came.

Every test uses the per-test throwaway store that ``tests/conftest.py`` pins
in the environment, because the ledger opens from the environment too.
"""

from __future__ import annotations

import os

import psycopg
import pytest

from scitex_cards import _inbox, _messaging
from scitex_cards._users import register_user


@pytest.fixture
def registered():
    """A registered agent: its inbox key is not its name."""
    return register_user(kind="agent", names=["alice"])


def _bodies(payload: dict) -> list[str]:
    return sorted(record["body"] for record in payload["notifications"])


def _forget_exchange(message: dict) -> None:
    """Point the notification at an exchange that is not in the ledger."""
    with psycopg.connect(os.environ["SCITEX_STORE_DSN"]) as conn:
        conn.execute(
            "UPDATE notifications SET exchange_id = %s WHERE msg_id = %s",
            ("xch_never_recorded", message["id"]),
        )


def test_a_registered_agent_reads_a_direct_message(registered):
    # Arrange
    _messaging.dm_send("alice", "hello", sender="bob")
    # Act
    payload = _messaging.poll_notifications("alice")
    # Assert
    assert _bodies(payload) == ["hello"]


def test_ack_on_read_returns_what_it_marks_as_seen(registered):
    # Arrange
    _messaging.dm_send("alice", "hello", sender="bob")
    # Act
    payload = _messaging.poll_notifications("alice", ack=True)
    # Assert
    assert _bodies(payload) == ["hello"]


def test_a_message_sent_before_registration_is_still_read():
    # Arrange
    _messaging.dm_send("alice", "early", sender="bob")
    register_user(kind="agent", names=["alice"])
    # Act
    payload = _messaging.poll_notifications("alice")
    # Assert
    assert _bodies(payload) == ["early"]


def test_a_message_without_a_ledger_entry_does_not_hide_the_others():
    # Arrange
    _forget_exchange(_messaging.dm_send("alice", "orphan", sender="bob"))
    _inbox.enqueue(
        "alice", event_type="commented", card_id="c1", body="other", actor="bob"
    )
    # Act
    payload = _messaging.poll_notifications("alice")
    # Assert
    assert _bodies(payload) == ["orphan", "other"]


# EOF
