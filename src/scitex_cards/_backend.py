#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The verb-level backend seam.

See ``docs/design/remote-hub-backend.md`` section 2.

One seam, above the storage engine and below the MCP/CLI surfaces: every
store-touching MCP tool calls ``get_backend().<verb>(...)`` instead of
importing the ``_store`` / ``_threads`` / ``_inbox`` / ``_help_wait`` verbs
directly. Two implementations exist by design:

- :class:`LocalBackend` — the passthrough to today's locked in-process verbs.
  ZERO behavior change: each method delegates to exactly the call the MCP
  tool made before the seam existed (including the dm/inbox compositions,
  which move here so a future HTTP backend can map each to ONE round trip).
- :class:`scitex_cards._backend_http.HubBackend` — the HTTP client for
  ``scitex-cards serve``, selected by ``SCITEX_CARDS_HUB_URL``.

A hub that cannot actually be used fails LOUD at the first call — never a
silent fall-through to the local file. A silent local fallback would mint
exactly the "separate copy of the store" the one-database ruling forbids
(operator, 2026-07-17; ADR-0010/0011).

``resolve_store`` and ``health`` are deliberately NOT backend verbs: they
stay local and become backend-AWARE (reporting which backend is active) when
the HTTP backend lands.

THE CURRENCY VISIBILITY ASYMMETRY (incident 2026-07-29). This seam is the
PYTHON rail, and it is deliberately NOT gated by
``_currency.check_currency()``: an agent whose CLI/MCP rail is already
REFUSING a stale install still reaches the operator through here, and taking
that last rail away would be strictly worse than the bug it fixes (settled;
see ``_currency.py``). It is, however, the only place such an agent will ever
look — DMs keep arriving, so nothing else prompts them to suspect their card
rail is dead. So the messaging verbs below call the NON-RAISING
``warn_if_stale_once()``, which logs once per process naming the sibling rail.
Deliberately NOT wired into the CLI (``_cli/_main.py``) or the MCP server
(``_cli/_mcp.py``): both already call ``check_currency()``, and reporting the
same fact twice on a rail that is already erroring is noise.
"""

from __future__ import annotations

import os
from typing import Any, Mapping

from . import _help_wait, _inbox, _store
from ._currency import warn_if_stale_once
from ._dm import read as _dm_read
from ._dm import threads as _threads
from ._inbox_confirm import confirm_notifications, warn_ack_on_read

_HUB_URL_ENV = "SCITEX_CARDS_HUB_URL"

#: The complete backend verb surface, 1:1 with the MCP task/DM/inbox tools
#: (docs/design/remote-hub-backend.md §3 coverage table). A backend MUST
#: implement every name; the parity test walks this tuple.
BACKEND_VERBS: tuple[str, ...] = (
    "add_task",
    "update_task",
    "complete_task",
    "get_task",
    "list_tasks",
    "summarize_tasks",
    "delete_task",
    "restore_task",
    "comment_task",
    "resolve_task",
    "reopen_task",
    "reassign_task",
    "rescore_task",
    "set_edge",
    "set_collaborator",
    "set_subscriber",
    "help_wait",
    "help_clear",
    "poll_notifications",
    "ack_notifications",
    "dm_send",
    "dm_list",
    "dm_hide",
)


class BackendUnavailableError(RuntimeError):
    """Raised when the configured backend cannot be constructed.

    Deliberately loud: the alternative (falling back to the local file when
    the hub is configured but unreachable) would silently write a second
    store — the exact state the one-database ruling forbids.
    """


class LocalBackend:
    """Passthrough to the locked in-process verbs — zero behavior change.

    Every method body is byte-for-byte the call its MCP tool made before
    the seam existed. The dm/inbox methods carry the COMPOSITION (thread
    key, ack, user resolution, heartbeat) that used to live inline in
    ``_mcp_skills`` — moved here so the future HTTP backend can implement
    each as one RPC instead of re-composing client-side.
    """

    name = "local"

    def __init__(self, *, warn_currency=warn_if_stale_once) -> None:
        """Bind the CURRENCY NOTICE this backend emits on every rail entry.

        Defaults to the real :func:`warn_if_stale_once`, so ``LocalBackend()``
        behaves exactly as before this parameter existed and no caller
        changes. It is a parameter at all because the property the notice must
        hold — A FAILING CURRENCY CHECK CANNOT TAKE THIS RAIL DOWN — is only
        observable by handing the backend a notice that FAILS, and the audit's
        no-mocks rule (PA-306 §3) names passing the collaborator in as the
        remedy for exactly this shape.

        Pass ``lambda: warn_if_stale_once(load_checker=...)`` to keep the REAL
        notice, with its real text, over an injected scitex-dev.
        """
        self._warn_currency = warn_currency

    # -- task verbs (1:1 with _store) ----------------------------------- #

    def add_task(self, tasks_path: Any = None, **fields: Any) -> dict:
        return _store.add_task(tasks_path, **fields)

    def update_task(self, tasks_path: Any, task_id: str, **fields: Any) -> dict:
        return _store.update_task(tasks_path, task_id, **fields)

    def complete_task(
        self,
        tasks_path: Any,
        task_id: str,
        by: str | None = None,
        pr_url: str | None = None,
    ) -> dict:
        return _store.complete_task(tasks_path, task_id, by=by, pr_url=pr_url)

    def get_task(self, tasks_path: Any, task_id: str) -> dict:
        return _store.get_task(tasks_path, task_id)

    def list_tasks(self, tasks_path: Any = None, **filters: Any) -> list:
        return _store.list_tasks(tasks_path, **filters)

    def summarize_tasks(
        self,
        tasks_path: Any = None,
        scope: str | None = None,
        assignee: str | None = None,
    ) -> dict:
        return _store.summarize_tasks(tasks_path, scope=scope, assignee=assignee)

    def delete_task(self, tasks_path: Any, task_id: str) -> dict:
        return _store.delete_task(tasks_path, task_id)

    def restore_task(
        self,
        tasks_path: Any,
        task: dict,
        refs: list[str] | None = None,
    ) -> dict:
        return _store.restore_task(tasks_path, task=task, refs=refs)

    def comment_task(
        self,
        tasks_path: Any,
        task_id: str,
        text: str,
        by: str | None = None,
    ) -> dict:
        return _store.comment_task(tasks_path, task_id, text, by=by)

    def resolve_task(
        self, tasks_path: Any, task_id: str, actor: str | None = None
    ) -> dict:
        return _store.resolve_task(tasks_path, task_id, actor=actor)

    def reopen_task(self, tasks_path: Any, task_id: str, by: str | None = None) -> dict:
        return _store.reopen_task(tasks_path, task_id, by=by)

    def reassign_task(
        self,
        tasks_path: Any,
        task_id: str,
        new_owner: str,
        by: str | None = None,
    ) -> dict:
        return _store.reassign_task(tasks_path, task_id, new_owner, by=by)

    def rescore_task(
        self,
        tasks_path: Any,
        task_id: str,
        *,
        urgency: int,
        importance: int,
        by: str | None = None,
    ) -> dict:
        return _store.rescore_task(
            tasks_path, task_id, urgency=urgency, importance=importance, by=by
        )

    # -- relationship verbs --------------------------------------------- #

    def set_edge(
        self,
        tasks_path: Any = None,
        *,
        action: str,
        kind: str,
        source: str,
        target: str,
    ) -> dict:
        return _store.set_edge(
            tasks_path, action=action, kind=kind, source=source, target=target
        )

    def set_collaborator(
        self,
        tasks_path: Any = None,
        *,
        task_id: str,
        who: str,
        action: str = "add",
    ) -> dict:
        return _store.set_collaborator(
            tasks_path, task_id=task_id, who=who, action=action
        )

    def set_subscriber(
        self,
        tasks_path: Any = None,
        *,
        task_id: str,
        who: str,
        action: str = "add",
    ) -> dict:
        return _store.set_subscriber(
            tasks_path, task_id=task_id, who=who, action=action
        )

    # -- help-wait verbs ------------------------------------------------ #

    def help_wait(
        self,
        tasks_path: Any,
        agent: str,
        question: str | None = None,
        host: str | None = None,
    ) -> dict:
        return _help_wait.help_wait(tasks_path, agent, question=question, host=host)

    def help_clear(self, tasks_path: Any, agent: str) -> dict:
        return _help_wait.help_clear(tasks_path, agent)

    # -- inbox (composition: user resolution + heartbeat + poll) -------- #

    def poll_notifications(
        self,
        agent: str,
        unseen_only: bool = True,
        ack: bool = False,
        store: Any = None,
        *,
        notification_id: str | None = None,
        limit: int | None = None,
        after: str | None = None,
        ledger_store: Any = None,
    ) -> dict:
        if notification_id is not None or limit is not None or after is not None:
            from ._notification_recovery import recover_notifications

            return recover_notifications(
                agent, unseen_only=unseen_only, ack=ack, store=store,
                notification_id=notification_id, limit=limit, after=after,
            )
        # CURRENCY VISIBILITY (module docstring): non-raising, warn-once.
        self._warn_currency()
        # HANDOVER IS NOT CONFIRMATION (_inbox_confirm): ack=True advances the
        # cursor at handover, so a consumer that dies before delivering has
        # destroyed the message. Deprecated, NOT changed — sac reads this path.
        deprecation = warn_ack_on_read() if ack else None
        from ._inbox_confirm import recipient_keys
        from ._users import touch_user

        # READ EVERY KEY CONFIRM WRITES. This used to resolve ONE key —
        # `user.id if user is not None else agent` — while
        # `_inbox_confirm.confirm_notifications` acks under BOTH the raw name
        # and the resolved `u_*` id, and `_mcp_channel.recipient_keys` drains
        # both. Those are DIFFERENT ROW SETS, deliberately (the drain keeps the
        # raw name for back-compat records keyed by name).
        #
        # `resolve_user` falls back to the raw name on ANY failure, so an
        # intermittent resolution made POLL ALTERNATE BETWEEN TWO INBOXES while
        # confirm always covered both. Measured by canary-resume-test as an
        # OSCILLATING `unconfirmed`: ack -> confirmed, next poll -> unconfirmed
        # again, then empty, then back, with no ack in between. No concurrency
        # and no second store required to produce it.
        #
        # Three call sites resolved keys three ways and two already agreed;
        # poll was the odd one out. They now share one function, so they cannot
        # disagree by construction.
        keys = recipient_keys(agent, store)
        recipient_id = keys[-1] if keys else agent
        # Liveness heartbeat — fail-soft, exactly as the tool did inline:
        # a stamping failure must never break the poll.
        try:
            touch_user(agent, store=store)
        except Exception:  # noqa: BLE001 — heartbeat must not break the poll
            import scitex_logging as slogging

            slogging.getLogger(__name__).warning(
                "poll_notifications: heartbeat failed for %r", agent, exc_info=True
            )
        # Union across keys, de-duplicated by id, first key wins. A record can
        # legitimately exist under only one key; reading their union is what
        # makes "nothing came back" mean "no rows under ANY key I know" rather
        # than "I looked under one key" — the distinction sac asked for.
        notifications: list = []
        seen_ids: set = set()
        notification_recipients: dict[str, str] = {}
        for key in keys:
            for record in _inbox.poll_inbox(
                key, unseen_only=unseen_only, mark_seen=ack, store=store
            ):
                rid = record.get("id")
                if rid is not None and rid in seen_ids:
                    continue
                if rid is not None:
                    seen_ids.add(rid)
                    notification_recipients[str(rid)] = key
                notifications.append(record)
        # An unconfirmed DM whose exchange ended in a terminal failure needs a
        # new immutable attempt. Reusing the failed xch would ask the consumer
        # to rewrite history; rotating here keeps the durable delivery id while
        # every poller observes the same successor exchange.
        from ._dm.exchange import (
            DmExchangeError,
            rotate_failed_notification_exchange,
        )
        from ._inbox_receipt import (
            outstanding_records_off_page,
            receipts,
            unconfirmed_ids,
        )

        outstanding = {
            notification_id
            for key in keys
            for notification_id in unconfirmed_ids(key, store=store)
        }

        def _maybe_rotate(row: dict, recipient_key: str) -> dict:
            """A failed-DM exchange gets one immutable successor per poll.

            One unusable ledger entry must not hide the whole inbox (with
            ack=True the rows are already seen, so raising would lose them).
            """
            if not (
                row.get("event_type") == "dm"
                and row.get("exchange_id")
                and row.get("id") in outstanding
            ):
                return row
            try:
                return rotate_failed_notification_exchange(
                    row, recipient=recipient_key, store=store, ledger_store=ledger_store
                )
            except DmExchangeError as exc:
                import scitex_logging as slogging

                slogging.getLogger(__name__).warning(
                    "poll_notifications: exchange %s of notification %s cannot be "
                    "renewed, returning the message unchanged: %s",
                    row.get("exchange_id"), row.get("id"), exc,
                )
                return row

        notifications = [
            _maybe_rotate(row, notification_recipients[str(row.get("id"))])
            for row in notifications
        ]

        # OUTSTANDING = the ids still awaiting confirmation (same set the
        # `unconfirmed` field reports), lifted to FULL RECORDS. The default page
        # is unseen-only and the channel drain marks a record `seen` the moment
        # it pushes it, so a record handed to a session that then died is seen,
        # unconfirmed, and ABSENT from `notifications` — yet still named by
        # `unconfirmed`. `outstanding` is the consumer-facing half of that
        # difference: the ids with their rows, so a poller need not fetch the
        # full history to learn what it was actually handed. Built from
        # `outstanding` + `receipts`, the same two sources `unconfirmed` uses,
        # so the two fields cannot disagree. A record already on the page is
        # not duplicated here. Pure read: advances no cursor, confirms nothing.
        receipts_by_id: dict[str, Mapping[str, Any]] = {}
        # EVERY key, like the page and `outstanding` above: what arrived before
        # the agent registered lives under its plain name.
        for key in keys:
            for receipt in receipts(key, store=store):
                rid = receipt.get("id")
                if rid is not None:
                    receipts_by_id[rid] = receipt
                    notification_recipients[str(rid)] = key
        outstanding_records = outstanding_records_off_page(
            notifications,
            sorted(outstanding),
            receipts_by_id,
            rotate=lambda r: _maybe_rotate(
                r, notification_recipients[str(r.get("id"))]
            ),
        )

        from ._store_target import store_label

        payload = {
            "agent": agent,
            "recipient_id": recipient_id,
            # WHICH STORE THESE ROWS CAME FROM. The confirm side reports the
            # same field, and the pair is the point: an empty poll and a
            # confirmation that answers `unknown` are BOTH what a correct call
            # against the wrong database looks like, and neither is
            # distinguishable on its own from "there is simply nothing here".
            # Two labels that disagree name the fault outright.
            #
            # ONE-SIDED, AND THE LIMIT IS NOT A DETAIL. Agreement covers only
            # the CLIENT's own read and write. The delivery daemon resolves
            # its target independently and stamps nothing, so the carded
            # incident — daemon on :5442, this poll AND the ack both on
            # :55432 — produces two AGREEING labels while the messages keep
            # arriving from a third store. Reading agreement as "no split"
            # is the false-reassurance this field must not manufacture.
            #
            # Resolved from `store`, the argument this poll actually read
            # through, so it cannot caption a target the read did not use.
            # A LABEL, deliberately, not an identity: `instance_id` would be
            # stronger — it separates two databases behind one loopback DSN —
            # but obtaining it OPENS A CONNECTION, and this is the poll/ack
            # path, run in a loop by every agent. See the card for why the
            # cheap half ships first.
            "store": store_label(store),
            "notifications": notifications,
            # The ids still awaiting confirmation, and the verb that confirms
            # them: the safe loop must be the OBVIOUS one to write from here.
            #
            # TWO THINGS THIS USED TO GET WRONG, both of which made the field
            # incapable of ever reporting the backlog it exists to report.
            #
            # It keyed on `seen`. The channel drain advances `seen` when it
            # pushes a record, so every pushed notification looked confirmed the
            # moment it was delivered — while `confirmed_at`, the only actual
            # evidence of delivery, stayed NULL. `is_confirmed` now owns that
            # distinction for every caller (see `_inbox_receipt`).
            #
            # And it was computed over `notifications`, i.e. over THIS PAGE.
            # The default page is unseen-only, and the drain has already marked
            # the rows seen, so the page is empty and the field was empty with
            # it — by construction, regardless of which column it read. Fixing
            # only the column would have produced a correct predicate applied to
            # nothing, and looked fixed.
            #
            # "What is still awaiting confirmation" is a property of the INBOX.
            # Measured 2026-08-11: a consumer polled, was told nothing was
            # outstanding, and had to query the rail directly to find the
            # notification it had just acted on.
            "unconfirmed": unconfirmed_ids(recipient_id, store=store),
            # The same ids as `unconfirmed`, lifted to full records — but ONLY
            # the ones the returned page did not already include (the seen-
            # but-unconfirmed rows the default unseen-only page omits). This is
            # the field a poller was previously forced to reconstruct by
            # fetching `unseen_only=false` and diffing against `unconfirmed`
            # on every call. See the construction comment above.
            "outstanding": outstanding_records,
            "confirm_with": "ack_notifications",
        }
        if deprecation is not None:
            payload["ack_on_read_deprecated"] = deprecation
        return payload

    def ack_notifications(
        self,
        agent: str,
        ids: "list[str] | str | None" = None,
        store: Any = None,
    ) -> dict:
        # CURRENCY VISIBILITY (module docstring): non-raising, warn-once.
        self._warn_currency()
        return confirm_notifications(agent, ids, store=store)

    # -- DMs (composition: thread key + ack + read) --------------------- #

    def dm_send(
        self,
        sender: str,
        to: str,
        body: str,
        store: Any = None,
        client_request_id: str | None = None,
        *,
        ledger_store: Any = None,
    ) -> dict:
        # CURRENCY VISIBILITY (module docstring): the confirmed entry point
        # from the incident. Non-raising and warn-once by contract, so the DM
        # still goes out even when the currency check itself is unhappy.
        self._warn_currency()
        from ._dm.exchange import new_client_request_id, persist_dm

        return persist_dm(
            sender,
            to,
            body,
            store=store,
            ledger_store=ledger_store,
            client_request_id=client_request_id or new_client_request_id(),
        )

    def dm_list(
        self,
        sender: str,
        peer: str | None = None,
        ack: bool = False,
        store: Any = None,
    ) -> dict:
        # CURRENCY VISIBILITY (module docstring): non-raising, warn-once.
        self._warn_currency()
        other = peer or _threads.OPERATOR_NAME
        key = _threads.thread_key(sender, other)
        if ack:
            # The messages and unread state are canonical, so ACK writes only
            # their receipts. A local sidecar lock must not block this rail.
            # Idempotent by `(message_id, reader)`.
            from ._dm import write as _dm_write

            unread_ids = [
                m["id"] for m in _dm_read.unread_for(sender, store=store, thread_id=key)
            ]
            if unread_ids:
                _dm_write.mark_read(unread_ids, sender, store=store)
        # THE STORE, NOT THE SIDECAR — the agent-facing half of the same defect.
        #
        # PRs #776/#777 moved the BOARD's list and pane onto `dm_messages` and
        # left THIS verb — the one every agent calls — on
        # `_threads.get_thread`, which reads `threads.json`, A PER-HOST FILE.
        #
        # Reproduced 2026-08-09 by two readers on one store, which is what makes
        # it undeniable rather than a hunch:
        #   scitex-agent-container (laptop)     dm_list(peer="…-04") -> 1 message
        #   scitex-agent-container-04 (compute) IDENTICAL query      -> []
        # Same DSN, same store_uuid 1d55dd6e-3d2a-4c24-a429-a78835ab988f, no
        # local fallback, Postgres reachable from both, and — checked, because
        # it was the obvious suspect — THE SAME PACKAGE VERSION 0.32.3 on both.
        # The only difference was which host's `threads.json` each client read.
        #
        # That is the operator's complaint in his own words: his messages do not
        # arrive at the agents' terminals. A per-host file cannot carry a
        # cross-host conversation, so an agent could not read its own peer DMs.
        messages = _dm_read.messages_in(key, store=store)
        return {"thread": key, "peer": other, "messages": messages}

    def dm_hide(
        self,
        sender: str,
        peer: str,
        hidden: bool = True,
        store: Any = None,
    ) -> dict:
        # Same composition shape as dm_list: derive the thread id from the
        # authenticated sender + the named peer, then fold the write through
        # the one verb that owns it. Hiding is view state, not content —
        # see set_thread_visibility — so this rides the DM rail, not delete.
        from ._dm import write as _dm_write

        key = _threads.thread_key(sender, peer)
        return _dm_write.set_thread_visibility(key, sender, hidden, store=store)


_LOCAL_BACKEND = LocalBackend()


def get_backend():
    """Resolve the active backend from the environment, per call.

    ``SCITEX_CARDS_HUB_URL`` unset (the default everywhere today) returns the
    shared :class:`LocalBackend` — behavior identical to before the seam.
    Set, it returns a fresh :class:`scitex_cards._backend_http.HubBackend`
    bound to that URL (fresh per call, deliberately: the client re-reads
    the token file lazily, so a rotation on the hub is picked up without
    any restart). A hub that cannot actually be used fails LOUD at the
    first call (:class:`HubBackendError`, a
    :class:`BackendUnavailableError` subclass) — never a silent local
    fallback, which would write a store the hub never sees.
    """
    url = os.environ.get(_HUB_URL_ENV)
    if url:
        from ._backend_http import HubBackend

        return HubBackend(url)
    return _LOCAL_BACKEND


__all__ = [
    "BACKEND_VERBS",
    "BackendUnavailableError",
    "LocalBackend",
    "get_backend",
]

# EOF
