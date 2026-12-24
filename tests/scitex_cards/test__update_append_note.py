#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""``update --append-note`` keeps the note's history; ``--note`` still replaces.

The live failure this pins (card hygiene, 2026-12-03): agents logged progress
with ``update --note "<line>"``, which REPLACES the whole note. Two passes over
~30 cards silently wiped each touched card's history (a 526-char note became the
294-char new line); it was recovered only from a JSON snapshot taken by chance.

Real round-trips against the canonical store, no mocks (Req STX-NM). Every
test requests the fail-LOUD ``postgres_dsn`` fixture. Each test makes ONE
assertion over (exit code, persisted state), with the minute stamp normalised
to ``[T]`` so the comparison is exact.
"""

from __future__ import annotations

import re

import pytest
from click.testing import CliRunner

from scitex_cards import _store
from scitex_cards._cli import main

_STAMP = re.compile(r"\[\d{4}-\d\d-\d\dT\d\d:\d\dZ\]")


def _card(note=None):
    """Insert a real card, optionally carrying a note."""
    kwargs = {"note": note} if note is not None else {}
    return _store.add_task(
        id="note-1",
        title="A card with a running log",
        status="in_progress",
        assignee="agent:test-suite",
        **kwargs,
    )


def _persisted():
    """(status, note with the stamp normalised) AS PERSISTED in the store."""
    card = _store.get_task(task_id="note-1")
    return card["status"], _STAMP.sub("[T]", card.get("note") or "")


def _update(*args):
    """Run the real CLI verb; return (exit code, persisted status, note)."""
    result = CliRunner().invoke(main, ["update", "note-1", *args])
    return (result.exit_code, *_persisted())


def test_append_note_keeps_the_old_note_and_adds_a_stamped_entry(postgres_dsn):
    # Arrange
    _card(note="first line of history")

    # Act
    outcome = _update("--append-note", "second line")

    # Assert
    assert outcome == (0, "in_progress", "first line of history\n\n[T] second line")


def test_append_note_on_an_empty_note_becomes_the_note(postgres_dsn):
    # Arrange
    _card()

    # Act
    outcome = _update("--append-note", "only line")

    # Assert
    assert outcome == (0, "in_progress", "[T] only line")


def test_note_still_replaces_the_whole_note(postgres_dsn):
    # Arrange
    _card(note="history")

    # Act
    outcome = _update("--note", "replacement")

    # Assert
    assert outcome == (0, "in_progress", "replacement")


def test_note_and_append_note_together_are_refused_and_nothing_is_written(
    postgres_dsn,
):
    # Arrange
    _card(note="history")

    # Act
    outcome = _update("--note", "x", "--append-note", "y")

    # Assert
    assert outcome == (1, "in_progress", "history")


def test_append_note_with_status_lands_in_one_update(postgres_dsn):
    # Arrange
    _card(note="history")

    # Act
    outcome = _update("--status", "deferred", "--append-note", "why it waits")

    # Assert
    assert outcome == (0, "deferred", "history\n\n[T] why it waits")


def test_append_note_refuses_a_note_kwarg(postgres_dsn):
    # Arrange
    _card(note="history")

    # Act
    def call():
        _store.append_note(None, "note-1", "x", note="y")

    # Assert
    with pytest.raises(TypeError, match="APPENDS"):
        call()


# EOF
