#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A block of ``card_lock`` saves once; the lock ends with that save.

The other writer here is a REAL one: a process of its own, with its own
``SCITEX_DIR``, that changes the card between the two saves of the block.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys

import pytest

from scitex_cards import _store
from scitex_cards._model import _save_doc_unlocked, load_doc
from scitex_cards._store_card_lock import card_lock
from scitex_cards._store_errors import CardLockReleasedError
from scitex_cards._store_single_card import read_card_or_raise, write_card_or_raise
from scitex_cards._store_target import resolve_store_target

_RENAME = "import scitex_cards._store as s; s.update_task(None, 'c1', title='theirs')"


def _another_host_renames_the_card(tmp_path) -> None:
    env = dict(
        os.environ,
        SCITEX_DIR=str(tmp_path / "other"),
        SCITEX_CARDS_TASKS_YAML_SHARED=str(tmp_path / "other" / "tasks.yaml"),
        SCITEX_CARDS_AGENT_ID="other",
    )
    subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _RENAME],
        env=env,
        check=True,
        timeout=60,
    )


@pytest.fixture
def lock_path(tmp_path):
    """One card, and the path whose folder holds this host's file lock."""
    _store.add_task(None, id="c1", title="ours", assignee="alice", created_by="op")
    return tmp_path / "tasks.yaml"


def _save_the_card_twice(lock_path, tmp_path) -> None:
    target = resolve_store_target(None)
    with card_lock(lock_path, "c1", one_card=True):
        card, _ = read_card_or_raise(target, "c1")
        write_card_or_raise(target, {**card, "note": "1"}, expected_revision=None)
        _another_host_renames_the_card(tmp_path)
        write_card_or_raise(target, {**card, "note": "2"}, expected_revision=None)


def _save_the_board_twice(lock_path, tmp_path) -> None:
    with card_lock(lock_path, "c1"):
        doc = load_doc(lock_path)
        _save_doc_unlocked(doc, lock_path, touched_ids=["c1"])
        _another_host_renames_the_card(tmp_path)
        doc["tasks"][0]["note"] = "2"
        _save_doc_unlocked(doc, lock_path, touched_ids=["c1"])


@pytest.mark.parametrize("save_twice", [_save_the_card_twice, _save_the_board_twice])
def test_a_second_save_does_not_erase_another_hosts_change(
    save_twice, lock_path, tmp_path
):
    # Arrange
    ignoring_the_refusal = contextlib.suppress(CardLockReleasedError)
    # Act
    with ignoring_the_refusal:
        save_twice(lock_path, tmp_path)
    # Assert
    assert _store.get_task(None, "c1")["title"] == "theirs"


@pytest.mark.parametrize("save_twice", [_save_the_card_twice, _save_the_board_twice])
def test_a_second_save_in_one_block_is_refused(save_twice, lock_path, tmp_path):
    # Arrange
    refusal = pytest.raises(CardLockReleasedError, match="new card_lock block")
    # Act
    # Assert
    with refusal:
        save_twice(lock_path, tmp_path)


@pytest.mark.parametrize(
    "read",
    [
        lambda path: read_card_or_raise(resolve_store_target(None), "c1"),
        lambda path: load_doc(path),
    ],
    ids=["one card", "whole board"],
)
def test_a_read_after_the_save_in_one_block_is_refused(read, lock_path):
    # Arrange
    target = resolve_store_target(None)
    refusal = pytest.raises(CardLockReleasedError)
    # Act
    # Assert
    with card_lock(lock_path, "c1", one_card=True):
        card, _ = read_card_or_raise(target, "c1")
        write_card_or_raise(target, card, expected_revision=None)
        with refusal:
            read(lock_path)


def test_a_new_block_after_the_save_can_save_again(lock_path):
    # Arrange
    target = resolve_store_target(None)
    # Act
    for note in ("1", "2"):
        with card_lock(lock_path, "c1", one_card=True):
            card, revision = read_card_or_raise(target, "c1")
            card["note"] = note
            write_card_or_raise(target, card, expected_revision=revision)
    # Assert
    assert _store.get_task(None, "c1")["note"] == "2"


# EOF
