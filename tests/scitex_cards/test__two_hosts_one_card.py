#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Two hosts change the same card at the same moment; neither change is lost.

A "host" is a process with its own ``SCITEX_DIR``: the file lock lives there,
so it excludes nobody on another host. Both processes share one PostgreSQL.

THIS IS A REAL RACE, repeated on several cards at one clock tick each. Before
the cards were held in the database it lost a change on 25 of 25 cards.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from scitex_cards import _store

_CARDS = [f"race-{i}" for i in range(6)]
_TICK_S = 0.8

#: One host: run ``VERB`` on each card at the agreed tick, print the failures.
_HOST = """
import sys, time
import scitex_cards._store as s
start = float(sys.argv[1])
for i, card in enumerate(sys.argv[2:]):
    time.sleep(max(0.0, start + i * {tick} - time.time()))
    try:
        {verb}
    except Exception as exc:
        print(type(exc).__name__)
"""


def _race(tmp_path, *verbs: str) -> list[list[str]]:
    """Run every verb as its own host over ``_CARDS``; return their failures."""
    start = str(time.time() + 4.0)
    hosts = []
    for number, verb in enumerate(verbs):
        env = dict(
            os.environ,
            SCITEX_DIR=str(tmp_path / f"host-{number}"),
            SCITEX_CARDS_AGENT_ID=f"host-{number}",
        )
        # The YAML path names the lock file's folder; each host has its own.
        env["SCITEX_CARDS_TASKS_YAML_SHARED"] = str(
            tmp_path / f"host-{number}" / "tasks.yaml"
        )
        code = _HOST.format(tick=_TICK_S, verb=verb)
        hosts.append(
            subprocess.Popen(
                [sys.executable, "-W", "ignore", "-c", code, start, *_CARDS],
                env=env,
                stdout=subprocess.PIPE,
                text=True,
            )
        )
    return [host.communicate(timeout=60)[0].split() for host in hosts]


def _stored() -> list[dict]:
    return [_store.get_task(None, card) for card in _CARDS]


@pytest.fixture
def cards():
    """The contested cards, present and open."""
    for card in _CARDS:
        _store.add_task(
            None, id=card, title=card, assignee="alice", created_by="op",
            status="in_progress",
        )


def test_a_note_and_a_completion_at_the_same_moment_both_survive(cards, tmp_path):
    # Arrange
    verbs = ('s.update_task(None, card, note="n")', "s.complete_task(None, card)")
    # Act
    _race(tmp_path, *verbs)
    # Assert
    assert [(t["status"], t.get("note")) for t in _stored()] == [
        ("done", "n") for _ in _CARDS
    ]


def test_only_one_host_can_create_an_id(tmp_path):
    # Arrange
    create = (
        's.add_task(None, id=card, title="t", assignee="a", created_by="a")'
    )
    # Act
    failures = _race(tmp_path, create, create)
    # Assert
    assert len(failures[0] + failures[1]) == len(_CARDS)


def test_a_card_deleted_on_another_host_stays_deleted(cards, tmp_path):
    # Arrange
    verbs = ('s.update_task(None, card, note="n")', "s.delete_task(None, card)")
    # Act
    _race(tmp_path, *verbs)
    # Assert
    assert _store.list_tasks(None) == []


# EOF
