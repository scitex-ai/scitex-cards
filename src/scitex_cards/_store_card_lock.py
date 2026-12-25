#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hold cards in the DATABASE for one read, change and write.

``_store_write._store_lock`` is an ``flock`` on a local file. It excludes
writers with the same ``SCITEX_DIR`` and nobody else, while the cards live in a
PostgreSQL shared by every host. Two hosts changing one card therefore both
read the old row, both wrote the whole row, and the second write erased the
first with both callers told they had succeeded.

:func:`card_lock` takes the file lock AND opens one transaction that holds the
cards the verb is about to change. The write (``mirror_doc_incremental``,
``write_card_or_raise``) runs on that same transaction, so its commit is what
lets the next writer read.

    named cards   shared board lock + one lock per id + ``SELECT .. FOR UPDATE``
    whole board   exclusive board lock

The per-id lock covers an id that has no row yet, where ``FOR UPDATE`` holds
nothing. ``FOR UPDATE`` covers everything that writes the row without this
module, a comment insert included (its foreign key needs the row).

ONLY TRANSACTION-LEVEL LOCKS. The fleet connects through a pooler in
transaction mode, where a session-level lock would stay behind on a server
connection that already serves somebody else.
"""

from __future__ import annotations

import contextlib
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

if TYPE_CHECKING:  # annotations only -- no driver is imported at runtime
    from ._backend_connect import StoreConnection

#: A writer that cannot get its card in this time fails with a clear database
#: error instead of hanging. One write takes well under a second.
LOCK_TIMEOUT = "30s"
#: A holder that stalls (stopped process, lost host) must not block the fleet: the
#: server ends its transaction, nothing of it is written, and the next writer goes
#: on. SHORTER than LOCK_TIMEOUT, so that a waiting writer succeeds, not fails.
IDLE_TIMEOUT = "20s"
#: The file lock is only the queue of one machine, so nobody waits longer for it.
FILE_LOCK_LIMIT_S = 20.0

_KEY = "hashtextextended('scitex-cards:' || current_schema() || ':' || {}, 0)"
_TIMEOUTS = (
    f"set_config('lock_timeout', '{LOCK_TIMEOUT}', true), "
    f"set_config('idle_in_transaction_session_timeout', '{IDLE_TIMEOUT}', true)"
)


class _Held:
    """The open transaction of one :func:`card_lock` block."""

    def __init__(self, target: str, conn: "StoreConnection", ids: list[str]):
        self.target = target
        self.conn = conn
        self.ids = ids
        self.locked = False

    def lock(self) -> None:
        """Take the locks (again after a commit, which released them)."""
        if self.locked:
            return
        board = _KEY.format("'board'")
        if not self.ids:
            self.conn.execute(f"SELECT {_TIMEOUTS}, pg_advisory_xact_lock({board})")
        else:
            self.conn.execute(
                f"SELECT {_TIMEOUTS}, pg_advisory_xact_lock_shared({board})"
            )
            # Sorted, so two writers of the same two cards cannot deadlock.
            self.conn.execute(
                "SELECT pg_advisory_xact_lock(key) FROM (SELECT "
                + _KEY.format("'card:' || id")
                + " AS key FROM unnest(?::text[]) AS id ORDER BY 1) AS keys",
                (self.ids,),
            )
            self.conn.execute(
                "SELECT id FROM tasks WHERE id = ANY(?::text[]) ORDER BY id FOR UPDATE",
                (self.ids,),
            )
        self.locked = True


_held: ContextVar["_Held | None"] = ContextVar("scitex_cards_held", default=None)


@contextlib.contextmanager
def card_lock(
    path: str | Path, *card_ids: str, one_card: bool = False
) -> Iterator[None]:
    """Hold ``card_ids`` (none named: the whole board) for a read-change-write.

    Everything read inside the block is what the previous writer committed.
    Nothing is written unless the block itself saves.

    ``one_card`` is for a verb that uses only ``read_card_or_raise`` and
    ``write_card_or_raise``. Those need no schema check, which costs more than
    the card itself.
    """
    from ._db import init_schema
    from ._store_canonical_read import _guarded_connection
    from ._store_target import resolve_store_target
    from ._store_write import _store_lock

    with _store_lock(Path(path), give_up_after_s=FILE_LOCK_LIMIT_S):
        target = resolve_store_target(None)
        conn = _guarded_connection(target)
        try:
            if not one_card:
                init_schema(conn, allow_migration=False)
            conn.commit()
            held = _Held(target, conn, sorted({str(i) for i in card_ids}))
            held.lock()
            token = _held.set(held)
            try:
                yield
            finally:
                _held.reset(token)
        finally:
            try:
                conn.rollback()
            finally:
                conn.close()


def held_connection(target: str) -> "StoreConnection | None":
    """The surrounding :func:`card_lock`'s connection to ``target``, for READING."""
    held = _held.get()
    return held.conn if held is not None and held.target == str(target) else None


def held_connection_for_write(target: str) -> "StoreConnection | None":
    """The same connection for a WRITE that ends in its own commit or rollback.

    Either one releases the locks, so a second write in one block takes them
    again here.
    """
    conn = held_connection(target)
    if conn is not None:
        held = _held.get()
        held.lock()
        held.locked = False
    return conn


__all__ = ["card_lock", "held_connection", "held_connection_for_write"]

# EOF
