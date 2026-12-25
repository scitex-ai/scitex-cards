#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A verb about one card leaves every other card as another host left it.

Host B completes ``theirs`` while host A changes ``mine``. These verbs used to
write A's whole old copy of the board, which reopened ``theirs``. Host B is a
real process with its own ``SCITEX_DIR``, repeatedly completing one of many
cards while host A works, so that some completions fall between A's read and
A's write.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from django.test import RequestFactory

from scitex_cards import _store
from scitex_cards._cli._loop import _auto_claim
from scitex_cards._django.handlers.stale import handle_archive
from scitex_cards._django.handlers.undo import handle_delete, handle_restore
from scitex_cards._help_wait import help_clear, help_wait
from scitex_cards._paths import resolve_tasks_path

_THEIRS = [f"theirs-{i}" for i in range(12)]

_HOST_B = """
import sys
import scitex_cards._store as s
print("ready", flush=True)
for card in sys.argv[1:]:
    s.complete_task(None, card)
"""


def _add(card_id: str, **fields) -> dict:
    fields.setdefault("status", "in_progress")
    return _store.add_task(
        None, id=card_id, title=card_id, assignee="alice", created_by="op", **fields
    )


def _post(handler, body: dict) -> None:
    request = RequestFactory().post(
        "/x", data=json.dumps(body, default=str), content_type="application/json"
    )
    handler(request, SimpleNamespace(store_path=resolve_tasks_path(None)))


def _claim(number: int) -> None:
    _auto_claim(
        resolve_tasks_path(None), _store.get_task(None, f"mine-{number}"),
        assignee="alice",
    )


def _archive(number: int) -> None:
    _post(handle_archive, {"id": f"mine-{number}", "reason": "no longer needed"})


def _delete(number: int) -> None:
    _post(handle_delete, {"id": f"mine-{number}"})


def _restore(number: int) -> None:
    card = {"id": f"back-{number}", "title": "t", "assignee": "alice"}
    _post(handle_restore, {"task": card, "refs": []})


@pytest.mark.parametrize(
    "act",
    [
        pytest.param(_claim, id="auto-claim"),
        pytest.param(lambda n: help_wait(None, f"agent-{n}"), id="help_wait"),
        pytest.param(
            lambda n: (help_wait(None, "agent"), help_clear(None, "agent")),
            id="help_clear",
        ),
        pytest.param(_archive, id="web-archive"),
        pytest.param(_delete, id="web-delete"),
        pytest.param(_restore, id="web-restore"),
    ],
)
def test_other_cards_keep_what_another_host_wrote(act, tmp_path):
    # Arrange
    for card in _THEIRS:
        _add(card)
    for number in range(40):
        _add(f"mine-{number}", status="deferred")
    env = dict(os.environ, SCITEX_DIR=str(tmp_path / "host-b"))
    env["SCITEX_CARDS_TASKS_YAML_SHARED"] = str(tmp_path / "host-b" / "tasks.yaml")
    host_b = subprocess.Popen(
        [sys.executable, "-W", "ignore", "-c", _HOST_B, *_THEIRS],
        env=env, stdout=subprocess.PIPE, text=True,
    )
    host_b.stdout.readline()
    # Act
    for number in range(40):
        if host_b.poll() is not None:
            break
        act(number)
    host_b.communicate(timeout=60)
    # Assert
    assert [_store.get_task(None, card)["status"] for card in _THEIRS] == [
        "done" for _ in _THEIRS
    ]


def test_a_picked_card_is_claimed_once():
    # Arrange
    path = resolve_tasks_path(None)
    picked = _add("job", status="deferred")
    time.sleep(0.01)
    # Act
    claims = [_auto_claim(path, picked, assignee=a) for a in ("alice", "bob")]
    # Assert
    assert claims == [True, False]


# EOF
