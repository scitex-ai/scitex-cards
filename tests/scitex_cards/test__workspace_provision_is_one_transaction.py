#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A workspace is provisioned in ONE transaction that holds the lock.

Behind a pooler in transaction mode a session-level advisory lock belongs to a
shared server connection, not to the caller. So the lock must be held by an open
transaction, on the connection that builds the card tables, until they exist.

No pooler is started here. What is checked is the property a pooler keeps: one
server connection stays with one client from BEGIN to the end of a transaction.

THE SECOND HALF IS STOPPED WITHOUT TOUCHING THE CODE: building the tables of a
new store takes the package's migration lock. While the test holds that lock on
a connection of its own, a provision waits in the middle of building tables.
"""

from __future__ import annotations

import concurrent.futures as cf
import contextlib
import os
import time
import uuid
from collections.abc import Iterator

import psycopg
import pytest

from scitex_cards._backend_connect import connect
from scitex_cards._db_foreign_keys import _ADVISORY_LOCK_KEY
from scitex_cards._workspace import (
    _PROVISION_LOCK_CLASS,
    ENV_WORKSPACE_DB,
    _provision_lock_key,
    _schema_for,
    provision_workspace_store,
)

_WAIT_S = 30.0
_ABSENT = object()


@pytest.fixture
def cluster(new_store):
    """A cluster with no registry table yet, named by the real variable."""
    dsn = new_store(bootstrap=False)
    previous = os.environ.get(ENV_WORKSPACE_DB, _ABSENT)
    os.environ[ENV_WORKSPACE_DB] = dsn
    try:
        yield dsn
    finally:
        if previous is _ABSENT:
            os.environ.pop(ENV_WORKSPACE_DB, None)
        else:
            os.environ[ENV_WORKSPACE_DB] = previous


@pytest.fixture
def tenants(cluster):
    """Eight identities nobody has provisioned; their schemas are dropped after."""
    run = f"onetx-{uuid.uuid4().hex[:12]}"
    identities = [(run, f"p{i}") for i in range(8)]
    try:
        yield identities
    finally:
        conn = connect(cluster, read_only=False, rows_by_name=True)
        try:
            for identity in identities:
                conn.execute(f'DROP SCHEMA IF EXISTS "{_schema_for(identity)}" CASCADE')
            conn.commit()
        finally:
            conn.close()


def _lock_holder(conn, identity) -> dict | None:
    """The backend holding ``identity``'s provision lock, and what it is doing."""
    row = conn.fetchone(
        "SELECT a.xact_start IS NOT NULL AS in_transaction, "
        "  EXISTS (SELECT 1 FROM pg_locks w WHERE w.pid = l.pid "
        "          AND w.locktype = 'advisory' AND NOT w.granted) AS builds_tables "
        "FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
        "WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 2 "
        "AND l.classid = ?::bigint::oid AND l.objid = ?::bigint::oid "
        "AND l.database = (SELECT oid FROM pg_database "
        "                  WHERE datname = current_database())",
        [_PROVISION_LOCK_CLASS, _provision_lock_key(_schema_for(identity)) % 2**32],
    )
    conn.rollback()
    return dict(row) if row else None


def _builds_tables(conn, application: str) -> bool:
    """Whether a connection named ``application`` waits for the migration lock.

    By name, because other tests on the same server wait for that lock too.
    """
    row = conn.fetchone(
        "SELECT count(*) AS n FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
        "WHERE a.application_name = ? AND l.locktype = 'advisory' "
        "AND NOT l.granted AND l.objsubid = 1 "
        "AND l.classid = ?::bigint::oid AND l.objid = ?::bigint::oid",
        [application, _ADVISORY_LOCK_KEY >> 32, _ADVISORY_LOCK_KEY & 0xFFFFFFFF],
    )
    conn.rollback()
    return row["n"] > 0


@pytest.fixture
def holder_during_second_half(cluster, tenants) -> Iterator[dict]:
    """Who holds the provision lock while the card tables are being built."""
    application = tenants[0][0]
    os.environ[ENV_WORKSPACE_DB] = f"{cluster}&application_name={application}"
    blocker = connect(cluster, read_only=False, rows_by_name=True)
    watcher = connect(cluster, read_only=True, rows_by_name=True)
    try:
        blocker.execute("SELECT pg_advisory_xact_lock(?)", [_ADVISORY_LOCK_KEY])
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            provision = pool.submit(provision_workspace_store, *tenants[0])
            try:
                deadline = time.monotonic() + _WAIT_S
                while not _builds_tables(watcher, application):
                    if provision.done() or time.monotonic() > deadline:
                        pytest.fail("the provision never reached the second half")
                    time.sleep(0.02)
                holder = _lock_holder(watcher, tenants[0])
            finally:
                blocker.rollback()
            provision.result(timeout=_WAIT_S)
        yield holder or {}
    finally:
        watcher.close()
        blocker.close()


def test_an_open_transaction_holds_the_lock_while_the_tables_are_built(
    holder_during_second_half,
):
    # Arrange
    holder = holder_during_second_half
    # Act
    in_transaction = holder.get("in_transaction")
    # Assert
    assert in_transaction is True


def test_the_connection_that_holds_the_lock_is_the_one_that_builds_the_tables(
    holder_during_second_half,
):
    # Arrange
    holder = holder_during_second_half
    # Act -- a second connection would starve in a pool of one.
    same_connection = holder.get("builds_tables")
    # Assert
    assert same_connection is True


def test_a_failed_provision_leaves_neither_a_lock_nor_a_registration(cluster, tenants):
    # Arrange -- a view named like a card table makes the second half fail.
    schema = _schema_for(tenants[0])
    conn = connect(cluster, read_only=False, rows_by_name=True)
    try:
        conn.execute(f'CREATE SCHEMA "{schema}"')
        conn.execute(f'CREATE VIEW "{schema}".tasks AS SELECT 1 AS id')
        conn.commit()
        # Act
        with contextlib.suppress(psycopg.Error):
            provision_workspace_store(*tenants[0])
        registered = conn.fetchone(
            "SELECT count(*) AS n FROM scitex_cards_workspaces WHERE schema_name = ?",
            [schema],
        )["n"]
        left = (_lock_holder(conn, tenants[0]), registered)
    finally:
        conn.close()
    # Assert
    assert left == (None, 0)


def test_first_provisions_of_different_workspaces_do_not_fail_each_other(tenants):
    # Arrange -- nobody has created the shared registry table yet.
    with cf.ThreadPoolExecutor(max_workers=len(tenants)) as pool:
        # Act
        futures = [pool.submit(provision_workspace_store, *t) for t in tenants]
        failures = [f.exception() for f in futures]
    # Assert
    assert failures == [None] * len(tenants)


def test_a_strict_default_isolation_level_does_not_break_a_race(cluster, tenants):
    # Arrange -- a waiter with an older snapshot would not see the winner's row.
    os.environ[ENV_WORKSPACE_DB] = cluster.replace(
        "options=", "options=-cdefault_transaction_isolation%3Dserializable%20"
    )
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        # Act
        futures = [pool.submit(provision_workspace_store, *tenants[0]) for _ in tenants]
        failures = [f.exception() for f in futures]
    # Assert
    assert failures == [None] * len(tenants)


# EOF
