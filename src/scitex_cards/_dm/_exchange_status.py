#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""StatusCode mapping for DM exchanges: accepted, failed, persisted-without-ledger.

Split out of :mod:`.exchange`, which re-exports every name here, so the
module stays one responsibility: opening and writing the ledger.
"""

from __future__ import annotations

from psycopg import Error as PostgresError
from scitex_dev.status import StatusCode

__all__ = [
    "accepted_status",
    "failure_status",
    "persisted_without_exchange_status",
]


def accepted_status(exchange_id: str, message_id: str) -> StatusCode:
    """The immediate, non-final status after the DM row commits."""
    return StatusCode(
        kind="http",
        code=202,
        message=(
            f"OBSERVED: DM {message_id} and its recipient notification "
            f"persisted in canonical PostgreSQL as exchange {exchange_id}. "
            "NOT ESTABLISHED: live visibility or "
            "recipient acknowledgement. NEXT: poll "
            f"`scitex-cards dm get-status {exchange_id} --json`."
        ),
    )


def failure_status(
    exc: Exception,
    exchange_id: str | None,
    *,
    persistence_known_absent: bool = False,
    stage: str = "persist",
) -> StatusCode:
    """Map observed failures onto native HTTP codes without exposing secrets."""
    from scitex_dev.store import StoreError

    from .._backend import BackendUnavailableError
    from .._messaging import AgentIdentityUnresolved
    from .._store_target import StoreTargetNotConfigured

    if isinstance(exc, AgentIdentityUnresolved):
        code = 400
        persistence_known = True
        observation = "sender identity was unresolved; the DM API was not called"
        action = (
            "set SCITEX_CARDS_AGENT_ID=<your-agent> or pass --sender, then rerun "
            "`scitex-cards dm send RECIPIENT MESSAGE`"
        )
    elif isinstance(exc, StoreTargetNotConfigured):
        code = 503
        persistence_known = True
        observation = "no canonical PostgreSQL target was configured"
        action = (
            "set SCITEX_STORE_DSN, then inspect it with "
            "`scitex-cards resolve-store` before retrying"
        )
    elif isinstance(exc, ModuleNotFoundError):
        code = 503
        persistence_known = True
        observation = "the PostgreSQL driver was unavailable before the write"
        action = "run `pip install scitex-cards`, then retry the command"
    elif isinstance(exc, (StoreError, PostgresError)):
        code = 503
        persistence_known = persistence_known_absent
        if stage == "config":
            from ._exchange_errors import ledger_failure_kind

            kind = ledger_failure_kind(exc)
            if kind == "privilege":
                code = 403
            descriptions = {
                "authentication": "PostgreSQL authentication refused the shared status-ledger connection",
                "privilege": "PostgreSQL refused required shared status-ledger privileges (SQLSTATE 42501)",
                "schema_access": "the ledger schema is missing or unavailable to this role; inspect provisioning and permissions",
                "unavailable": "the shared PostgreSQL status ledger could not be opened",
            }
            observation = descriptions[kind] + " before DM persistence"
            action = (
                "have the datastore administrator inspect SCITEX_STORE_DSN and "
                "the scoped ledger role/schema, then run `scitex-cards health` before retrying"
            )
        else:
            observation = (
                "the canonical PostgreSQL DM/notification write returned no "
                "durable result"
            )
            action = (
                "run `scitex-cards health`; inspect dm_messages and "
                "notifications by the quoted exchange before sending again"
            )
    elif isinstance(exc, BackendUnavailableError):
        detail = str(exc).lower()
        if "token" in detail or "auth" in detail or "bearer" in detail:
            code = 401
            persistence_known = True
            observation = "the configured hub rejected or lacked credentials"
            action = "run `scitex-cards hub doctor`, re-provision the token, then retry"
        elif "identity" in detail or "x-scitex-agent" in detail:
            code = 400
            persistence_known = True
            observation = "the configured hub received no sender identity"
            action = (
                "set SCITEX_CARDS_AGENT_ID=<your-agent> or pass --sender, then retry"
            )
        else:
            code = 503
            persistence_known = False
            observation = "the configured canonical hub route returned no DM result"
            action = (
                "run `scitex-cards hub doctor`; inspect dm_messages before retrying"
            )
    elif isinstance(exc, ValueError):
        code = 400
        persistence_known = True
        observation = "sender, recipient, or message validation was refused"
        action = "supply non-empty values, then rerun `scitex-cards dm send --help`"
    else:
        code = 500
        persistence_known = persistence_known_absent
        observation = (
            "the shared PostgreSQL ledger could not be opened"
            if persistence_known_absent
            else "the DM API returned no durable message id"
        )
        action = (
            "verify SCITEX_STORE_DSN names the writable "
            "canonical PostgreSQL, then run `scitex-cards health`"
            if persistence_known_absent
            else "run `scitex-cards health`; inspect dm_messages before retrying"
        )
    exchange_label = f" for exchange {exchange_id}" if exchange_id else ""
    persistence = (
        f"No DM was persisted{exchange_label}."
        if persistence_known
        else (
            "NOT ESTABLISHED: whether the request produced a durable DM"
            f"{exchange_label}."
        )
    )
    return StatusCode(
        kind="http",
        code=code,
        message=(f"OBSERVED: {observation}. {persistence} NEXT: {action}."),
    )


def persisted_without_exchange_status(exchange_id: str, message_id: str):
    """Status for a durable DM whose ledger write was not observed."""
    return StatusCode(
        kind="http",
        code=500,
        message=(
            f"OBSERVED: DM {message_id} persisted, but exchange {exchange_id} "
            "was not observed in the status ledger. NOT ESTABLISHED: live "
            "visibility or acknowledgement. NEXT: run `scitex-cards health`, "
            "inspect dm_messages by the quoted message id, and repair the "
            "status-ledger route before sending again."
        ),
    )


# EOF
