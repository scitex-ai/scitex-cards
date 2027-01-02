#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Every change of a card reaches the people it concerns."""

from __future__ import annotations

import http.server
import json
import threading

import pytest

from scitex_cards import _store
from scitex_cards._backend import LocalBackend
from scitex_cards._inbox import poll_inbox
from scitex_cards._notification_watch import watch_notifications
from scitex_cards._paths import resolve_tasks_path
from scitex_cards._store_upsert import upsert_task
from scitex_cards._users import add_alias, register_user, resolve_user
from scitex_cards._wake_watcher import WatcherState, run_watcher_once


class _Agent(http.server.BaseHTTPRequestHandler):
    """An agent's ``/v1/turn``: refuses the first ``refusals`` wakes."""

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        refused = self.server.refusals > 0
        self.server.refusals -= 1
        if not refused:
            self.server.received.append(body["task_id"])
        self.send_response(503 if refused else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        """Quiet."""


@pytest.fixture
def agent():
    """``zoe`` listens, and her port is in the users registry."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _Agent)
    server.received, server.refusals = [], 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    register_user(kind="agent", names=["zoe"], a2a_port=server.server_address[1])
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def watch(agent):
    """One tick of the watcher at a given time; the first one only looks."""
    state, path = WatcherState(), resolve_tasks_path(None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("tasks: []\n")

    def _tick(now: float) -> None:
        run_watcher_once(path, state, now=now, min_wake_interval_s=30.0)

    _add("seed")
    _tick(0.0)
    return _tick


def _add(card: str) -> None:
    _store.add_task(None, id=card, title="t", assignee="zoe", created_by="bob")


def _events(name: str) -> list[tuple[str, str]]:
    return [(n["event_type"], n["card_id"]) for n in poll_inbox(resolve_user(name).id)]


def test_a_new_card_wakes_the_agent_in_the_registry(watch, agent):
    # Arrange
    _add("c1")
    # Act
    watch(1.0)
    # Assert
    assert agent.received == ["c1"]


def test_a_second_change_in_the_window_is_sent_after_it(watch, agent):
    # Arrange
    _add("c1")
    watch(1.0)
    _add("c2")
    watch(11.0)
    # Act
    watch(41.0)
    # Assert
    assert agent.received == ["c1", "c2"]


def test_a_refused_wake_is_sent_again(watch, agent):
    # Arrange
    agent.refusals = 1
    _add("c1")
    watch(1.0)
    # Act
    watch(41.0)
    # Assert
    assert agent.received == ["c1"]


def test_two_comments_in_one_second_both_arrive():
    # Arrange
    register_user(kind="agent", names=["zoe"])
    _add("c1")
    # Act
    for number in range(4):
        _store.comment_task(None, "c1", f"note {number}", by="bob")
    # Assert
    assert _events("zoe").count(("commented", "c1")) == 4


def test_a_new_owner_set_by_update_hears_about_it():
    # Arrange
    register_user(kind="agent", names=["alice"])
    _add("c1")
    # Act
    _store.update_task(None, "c1", assignee="alice")
    # Assert
    assert ("reassigned", "c1") in _events("alice")


def test_an_update_of_the_assignee_changes_the_whole_owner():
    # Arrange
    _store.add_task(None, id="c1", title="t", agent="zoe", created_by="bob")
    # Act
    card = _store.update_task(None, "c1", assignee="alice")
    # Assert
    assert (card["agent"], card["assignee"]) == ("alice", "alice")


def test_a_message_from_before_the_registration_stays_open():
    # Arrange
    _add("c1")
    first = LocalBackend().poll_notifications(agent="zoe", ack=True)
    register_user(kind="agent", names=["zoe"])
    # Act
    later = LocalBackend().poll_notifications(agent="zoe")
    # Assert
    assert [r["id"] for r in later["outstanding"]] == [
        r["id"] for r in first["notifications"]
    ]


def test_the_doorbell_rings_for_an_agent_that_registers_while_it_waits():
    # Arrange
    with watch_notifications("quin", timeout=10) as doorbell:
        user = register_user(kind="agent", names=["quin"])
        _store.add_task(None, id="c1", title="t", assignee="quin", created_by="bob")
        # Act
        rung = next(doorbell, None)
    # Assert
    assert rung is not None and rung["recipient_id"] == user.id


def test_the_doorbell_rings_for_an_alias_added_while_it_waits():
    # Arrange
    user = register_user(kind="agent", names=["quin"])
    with watch_notifications("quinn", timeout=10) as doorbell:
        add_alias(user.id, "quinn")
        _store.add_task(None, id="c1", title="t", assignee="quinn", created_by="bob")
        # Act
        rung = next(doorbell, None)
    # Assert
    assert rung is not None and rung["recipient_id"] == user.id


def test_an_upsert_that_creates_tells_the_owner():
    # Arrange
    register_user(kind="agent", names=["zoe"])
    # Act
    upsert_task(id="c1", title="t", status="in_progress", assignee="zoe")
    # Assert
    assert _events("zoe") == [("created", "c1")]


def test_an_upsert_that_reopens_tells_the_subscribers():
    # Arrange
    register_user(kind="agent", names=["alice"])
    _add("c1")
    _store.set_subscriber(task_id="c1", who="alice")
    _store.complete_task(None, "c1", by="zoe")
    # Act
    upsert_task(id="c1", title="t", status="in_progress")
    # Assert
    assert _events("alice")[-1] == ("status_changed", "c1")


# EOF
