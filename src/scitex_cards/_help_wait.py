#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Help-wait / help-clear card semantics — the "agent is stuck waiting on the
operator" card as a first-class verb pair.

Background (SoC lift)
---------------------
A dotfiles Notification hook used to hand-roll these cards by shelling out to
the generic ``scitex-cards add / update / list-tasks`` verbs. Whenever the card
schema drifted, the hook broke *silently*. Lifting the semantics into the
package makes scitex-cards the single source of truth; the hook becomes a thin
trigger that calls one verb (``help-wait`` / ``help-clear``).

Card contract (byte-for-byte what the old hook produced, so this is a drop-in
replacement):

  - id:            ``help-<agent>-waiting``
  - title:         ``[help] <agent> waiting on operator decision``
  - status:        ``blocked``
  - blocker:       ``operator-decision``  (a valid ``VALID_BLOCKERS`` member
                   on a ``status=blocked`` row)
  - assignee:      ``<agent>``
  - scope:         ``agent:<agent>``
  - host:          the ``host`` arg if given, else best-effort hostname
  - last_activity: current UTC ISO-8601
  - note:          the question text (or a placeholder when empty)

The functions REUSE the package's model store I/O (``load_tasks`` /
``_save_tasks_unlocked`` / ``_store_lock``) so comment / key-order
round-tripping and validation are preserved — no bespoke YAML I/O here.

Leaving-``done`` clears the completion stamp. A ``help-<agent>-waiting``
card is an ordinary store row, so it can reach ``done``+stamped through
any stamping writer (``complete_task`` stamps ``_log_meta.completed_{at,by}``)
and the agent's NEXT wait then re-runs this verb: without a clear the flip
back to ``blocked`` keeps ``completed_at`` on a live row — the
phantom-delivery row ``fleet/timing.py`` + ``timeline.py`` aggregate on
``completed_at`` alone (same honesty class as the board ``/reopen``,
``/restore``, ``/archive`` and upsert stamp clears). The existing-card
branch therefore calls the named
``_clear_completion_stamp_on_leaving_done`` clock after the flip, before
the save — never two inline pops. ``help_clear`` entering ``done``
deliberately does NOT stamp (mixed convention: the board Resolve button
and ``update_task``→``done`` do not stamp either; only ``complete_task``
does), so a pure wait/clear cycle never mints a stamp in the first place.
"""

from __future__ import annotations

from pathlib import Path

from ._store import _resolved_store, _utc_now_iso
from ._store_card_lock import card_lock
from ._store_single_card import read_card_or_raise, write_card_or_raise
from ._store_target import resolve_store_target
from ._task import _is_tombstoned

#: Placeholder note when the caller passes no question text. Matches the
#: dotfiles hook's "no question captured" wording so the card reads the same
#: whether it was minted by the old hook or the new verb.
HELP_WAIT_PLACEHOLDER = "(agent is waiting on the operator; no question text captured)"


def _best_effort_hostname() -> str:
    """Resolve a hostname the way the dotfiles hook did (best-effort).

    ``socket.gethostname()`` is the portable POSIX probe; a bare exception
    (extremely rare — e.g. a sandbox with no name configured) degrades to
    ``"unknown"`` rather than blowing up the card.
    """
    import socket

    try:
        name = socket.gethostname()
    except Exception:  # pragma: no cover — extremely rare environments
        return "unknown"
    return name or "unknown"


def help_card_id(agent: str) -> str:
    """Canonical card id for an agent's help-wait card: ``help-<agent>-waiting``."""
    return f"help-{agent}-waiting"


def help_wait(
    store: str | Path | None = None,
    agent: str | None = None,
    *,
    question: str | None = None,
    host: str | None = None,
) -> dict:
    """UPSERT the canonical "agent is waiting on the operator" card.

    Idempotent: exactly ONE ``help-<agent>-waiting`` card per agent. A re-run
    refreshes ``note`` + ``last_activity`` (and ``host`` / status / blocker)
    in place rather than inserting a duplicate. The whole read-decide-write
    runs under the store lock so two concurrent callers can't both miss the
    existing card and double-insert.

    ``agent`` is taken as already-sanitized by the caller (the hook owns
    sanitization); this only trims surrounding whitespace. Returns the
    upserted card mapping (a fresh dict).

    A re-wait on a ``done``+stamped card (completed elsewhere, e.g. via the
    ``done`` verb) leaves ``done`` for ``blocked`` — that transition clears
    ``_log_meta.completed_{at,by}`` via the named
    ``_clear_completion_stamp_on_leaving_done`` clock (phantom-delivery:
    ``fleet/timing.py`` + ``timeline.py`` aggregate ``completed_at`` alone),
    same honesty class as the board ``/reopen`` fix.
    """
    agent = (agent or "").strip()
    if not agent:
        raise ValueError("help_wait: 'agent' is required and must be non-empty")
    note = question if (question and str(question).strip()) else HELP_WAIT_PLACEHOLDER
    host_eff = host if host else _best_effort_hostname()
    title = f"[help] {agent} waiting on operator decision"
    card_id = help_card_id(agent)
    resolved = _resolved_store(store)
    resolved.parent.mkdir(parents=True, exist_ok=True)

    # The card is held in the database for the whole read-decide-write, so two
    # callers cannot both see "no card", and only this ONE card is written.
    target = resolve_store_target(None)
    with card_lock(resolved, card_id, one_card=True):
        existing, _ = read_card_or_raise(target, card_id)
        if existing is not None and _is_tombstoned(existing):
            existing = None  # a deleted card: start a fresh one in its place
        if existing is not None:
            # Capture the prior status BEFORE the flip: the clock below keys
            # on the transition, and the assignment overwrites the evidence.
            prior_status = existing.get("status")
            existing["title"] = title
            existing["status"] = "blocked"
            existing["blocker"] = "operator-decision"
            existing["assignee"] = agent
            existing["scope"] = f"agent:{agent}"
            existing["host"] = host_eff
            existing["note"] = note
            existing["last_activity"] = _utc_now_iso()
            # A re-wait on a `done`+stamped card leaves `done`: drop the
            # completion stamp via the named clock (same honesty class as the
            # board `/reopen` fix) — never two inline pops. A refresh of an
            # already-`blocked` card is not a transition, so its (absent)
            # stamp state is untouched.
            from ._store_clocks import _clear_completion_stamp_on_leaving_done

            _clear_completion_stamp_on_leaving_done(existing, prior_status)
            write_card_or_raise(
                target,
                existing,
                expected_revision=None,
                # Help-wait refresh only reads and changes its own card.
                check_store_payloads=False,
            )
            return dict(existing)
        stamp = _utc_now_iso()
        new = {
            "id": card_id,
            "title": title,
            "status": "blocked",
            "blocker": "operator-decision",
            "assignee": agent,
            "scope": f"agent:{agent}",
            "host": host_eff,
            "note": note,
            "created_at": stamp,
            "last_activity": stamp,
        }
        write_card_or_raise(
            target,
            new,
            expected_revision=None,
            # Help-wait can open its own card beside an unrelated broken row.
            check_store_payloads=False,
        )
        return dict(new)


def help_clear(
    store: str | Path | None = None,
    agent: str | None = None,
) -> dict:
    """Resolve the agent's ``help-<agent>-waiting`` card (status=done, clear blocker).

    No-op when the card does not exist — returns ``{"task_id": <id>,
    "cleared": False}`` rather than raising, so the thin hook trigger can call
    this unconditionally (the operator may have already resolved the card on
    the board). When the card IS present it flips ``status`` to ``done`` and
    drops the ``blocker`` field (same in-place mutation contract as the board
    Resolve button).
    """
    agent = (agent or "").strip()
    if not agent:
        raise ValueError("help_clear: 'agent' is required and must be non-empty")
    card_id = help_card_id(agent)
    resolved = _resolved_store(store)
    store_target = resolve_store_target(None)
    with card_lock(resolved, card_id, one_card=True):
        target, _ = read_card_or_raise(store_target, card_id)
        if target is None:
            return {"task_id": card_id, "cleared": False}
        target["status"] = "done"
        target.pop("blocker", None)
        target["last_activity"] = _utc_now_iso()
        write_card_or_raise(
            store_target,
            target,
            expected_revision=None,
            # Help-clear has the same single-card scope as help-wait refresh.
            check_store_payloads=False,
        )
        return {"task_id": card_id, "cleared": True, "task": dict(target)}


__all__ = [
    "HELP_WAIT_PLACEHOLDER",
    "help_card_id",
    "help_clear",
    "help_wait",
]

# EOF
