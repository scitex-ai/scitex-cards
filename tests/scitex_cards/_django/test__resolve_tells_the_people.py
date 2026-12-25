#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The web button Resolve tells the same people as ``complete_task``."""

from __future__ import annotations

import json

import pytest
from django.test import RequestFactory

from scitex_cards import _store
from scitex_cards._django.handlers.resolve import handle_resolve
from scitex_cards._django.services import get_board
from scitex_cards._inbox import poll_inbox
from scitex_cards._paths import resolve_tasks_path
from scitex_cards._users import register_user, resolve_user


@pytest.fixture
def card():
    """``zoe`` owns the card ``c1``."""
    register_user(kind="agent", names=["zoe"])
    return _store.add_task(
        None, id="c1", title="t", assignee="zoe", created_by="zoe"
    )


def _resolve():
    path = resolve_tasks_path(None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    request = RequestFactory().post(
        "/resolve",
        data=json.dumps({"id": "c1", "actor": "operator"}),
        content_type="application/json",
    )
    return handle_resolve(request, get_board())


@pytest.fixture
def resolved(card):
    """The operator has resolved the card on the board."""
    return _resolve()


def test_the_owner_hears_that_the_card_is_done(resolved):
    # Arrange
    owner = resolve_user("zoe").id
    # Act
    events = [n["event_type"] for n in poll_inbox(owner)]
    # Assert
    assert "completed" in events


def test_the_card_has_a_completion_time(resolved):
    # Arrange
    card = _store.get_task(None, "c1")
    # Act
    stamp = (card.get("_log_meta") or {}).get("completed_at")
    # Assert
    assert stamp


def test_a_deleted_card_is_not_found(card):
    # Arrange
    _store.delete_task(None, "c1")
    # Act
    response = _resolve()
    # Assert
    assert response.status_code == 404


# EOF
