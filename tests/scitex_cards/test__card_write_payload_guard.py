"""Creation keeps the store's missing-payload guard on the single-card path."""

from contextlib import closing

import pytest
from conftest import seed_db_from_doc

from scitex_cards import add_task
from scitex_cards._db import connect
from scitex_cards._db_export import ExportRefused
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
