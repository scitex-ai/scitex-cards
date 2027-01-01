"""Exercise every single-card write route beside an unreadable row."""

import ast
from collections import Counter
from contextlib import closing
from json import JSONDecodeError
from pathlib import Path

import pytest
from conftest import seed_db_from_doc

from scitex_cards import add_task, comment_task, complete_task, update_task
from scitex_cards._cli._loop import _auto_claim
from scitex_cards._db import connect
from scitex_cards._db_export import ExportRefused
from scitex_cards._help_wait import help_clear, help_wait
from scitex_cards._store import get_task
from scitex_cards._store_list import _resolved_store
from scitex_cards._store_single_card import write_card_or_raise
from scitex_cards._store_target import resolve_store_target


@pytest.mark.parametrize(
    ("table", "payload", "row_id"),
    [
        ("tasks", "card_json", "old-card"),
        ("users", "record_json", "u_000000000001"),
    ],
)
def test_create_refuses_missing_payload_in_another_row(table, payload, row_id):
    # Arrange
    store = resolve_store_target(None)
    seed_db_from_doc(
        {
            "tasks": [{"id": "old-card", "title": "Old", "status": "deferred"}],
            "users": [{"id": "u_000000000001", "kind": "agent", "names": ["a"]}],
        },
        store,
    )
    with closing(connect(store)) as conn:
        conn.execute(f"UPDATE {table} SET {payload} = NULL WHERE id = ?", (row_id,))
        conn.commit()

    # Act
    # Assert
    with pytest.raises(ExportRefused, match=row_id):
        add_task(
            id="new-card", title="New", status="deferred", assignee="a", created_by="a"
        )


_USER = "u_000000000001"
_PR = "https://github.com/example/research/pull/1"


@pytest.fixture
def seeded_store():
    store = resolve_store_target(None)
    seed_db_from_doc(
        {
            "tasks": [
                {"id": "open-card", "title": "Open", "status": "deferred"},
                {"id": "done-card", "title": "Done", "status": "done"},
            ],
            "users": [{"id": _USER, "kind": "agent", "names": ["a"]}],
        },
        store,
    )
    help_wait(agent="waiting", question="First question", host="test-host")
    return store


def _set_user_payload(store, payload):
    with closing(connect(store)) as conn:
        conn.execute("UPDATE users SET record_json = ? WHERE id = ?", (payload, _USER))
        conn.commit()


@pytest.fixture
def store_beside_unreadable_user(seeded_store):
    _set_user_payload(seeded_store, None)
    return seeded_store


@pytest.mark.parametrize("operation", ["add", "update", "complete", "link", "default"])
@pytest.mark.parametrize(
    ("payload", "error", "message"),
    [
        pytest.param(None, ExportRefused, _USER, id="missing"),
        pytest.param("{", JSONDecodeError, "Expecting property name", id="malformed"),
    ],
)
def test_strict_writers_refuse_an_unreadable_row(
    seeded_store, operation, payload, error, message
):
    # Arrange
    _set_user_payload(seeded_store, payload)
    actions = {
        "add": lambda: add_task(
            id="new-card", title="New", status="deferred", assignee="a", created_by="a"
        ),
        "update": lambda: update_task(task_id="open-card", title="Changed"),
        "complete": lambda: complete_task(task_id="open-card", by="a"),
        "link": lambda: complete_task(task_id="done-card", by="a", pr_url=_PR),
        "default": lambda: write_card_or_raise(
            seeded_store,
            {"id": "new-card", "title": "New", "status": "deferred"},
            expected_revision=None,
            expect_absent=True,
        ),
    }

    # Act
    # Assert
    with pytest.raises(error, match=message):
        actions[operation]()


def test_comment_still_works_beside_an_unreadable_row(store_beside_unreadable_user):
    # Arrange
    text = "Research note"

    # Act
    comment_task(task_id="open-card", text=text, by="a")
    comments = get_task(task_id="open-card")["comments"]

    # Assert
    assert comments[-1]["text"] == text


@pytest.mark.parametrize(
    ("operation", "card_id", "field", "expected"),
    [
        ("help-create", "help-new-waiting", "note", "First question"),
        ("help-refresh", "help-waiting-waiting", "note", "Second question"),
        ("help-clear", "help-waiting-waiting", "status", "done"),
        ("auto-claim", "open-card", "status", "in_progress"),
    ],
)
def test_existing_single_card_writers_still_work_beside_an_unreadable_row(
    store_beside_unreadable_user, operation, card_id, field, expected
):
    # Arrange
    actions = {
        "help-create": lambda: help_wait(
            agent="new", question="First question", host="test-host"
        ),
        "help-refresh": lambda: help_wait(
            agent="waiting", question="Second question", host="test-host"
        ),
        "help-clear": lambda: help_clear(agent="waiting"),
        "auto-claim": lambda: _auto_claim(
            _resolved_store(None), get_task(task_id="open-card"), assignee="a"
        ),
    }

    # Act
    actions[operation]()
    value = get_task(task_id=card_id)[field]

    # Assert
    assert value == expected


def test_only_legacy_single_card_write_sites_skip_the_store_payload_check():
    # Arrange
    source = Path(__file__).resolve().parents[2] / "src" / "scitex_cards"
    allowed = {"_store_comment.py": 1, "_help_wait.py": 3, "_cli/_loop.py": 1}

    # Act
    exceptions = Counter()
    for path in source.rglob("*.py"):
        code = path.read_text(encoding="utf-8")
        if "check_store_payloads" not in code:
            continue
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, ast.keyword) and node.arg == "check_store_payloads":
                if not (
                    isinstance(node.value, ast.Constant) and node.value.value is True
                ):
                    exceptions[path.relative_to(source).as_posix()] += 1

    # Assert
    assert exceptions == allowed
