#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CARD-DATA invariants — "is the DATA telling the truth?"

Split out of ``_health`` (PURE MOVE for the existing check — no behaviour change),
which re-exports every name below so ``from scitex_cards._health import
_check_terminal_state_honest`` keeps working. Same contract as the ``_store_write``
and ``_mcp_server`` splits: a split must leave the original module re-exporting its
public API, or it is a rename with extra steps.

``_health`` asks whether the INSTALLATION is wired up (store resolvable, agent id
resolvable, notifyd alive, channel draining). This module asks a different question,
with different inputs and different fixes: DO THE CARDS CONTRADICT THEMSELVES?

    _check_terminal_state_honest   a closed card must not also be open, and a card
                                   that is not `done` must not carry a completion
                                   stamp.
    _check_no_falsely_blocked      a card blocked on dependencies that have ALL
                                   finished is not blocked — it is unstarted.

Both are the same species, and it is this repo's most persistent defect:
A FACT WRITTEN IN ONE PLACE AND BELIEVED IN ANOTHER, WITH NOTHING FORCING THEM TO
AGREE. Each check is one query rather than a note in a file nobody re-reads, because
AN INVARIANT NOBODY RUNS IS NOT AN INVARIANT.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._task import _is_tombstoned

#: A card that carries ``_log_meta.closed_at`` has been CLOSED. These are the
#: statuses that mean it is still OPEN. The two sets must not intersect.
_OPEN_STATUSES = ("goal", "in_progress", "blocked", "deferred")

#: Every ``_log_meta`` key that means "this card was closed". If you add one,
#: ADD IT HERE **and** give it a rule in _check_terminal_state_honest — that
#: check reported ok on 5 real cards because it knew `closed_at` and had never
#: been told about `completed_at`. test__completion_stamp_honesty pins that
#: every marker listed here is actually enforced, so a new entry cannot be
#: added decoratively.
_CLOSURE_MARKERS = ("closed_at", "completed_at")

#: The only status that means the work was DELIVERED. `cancelled` and `failed`
#: are terminal but are NOT completions, and must never carry `completed_at`.
_COMPLETED_STATUS = "done"


def _check_terminal_state_honest(store: str | Path | None) -> dict[str, Any]:
    """ok when no card is CLOSED and OPEN at the same time.

    THE INVARIANT: a card that carries ``_log_meta.closed_at`` OR
    ``_log_meta.completed_at`` was closed. It cannot also be sitting in
    ``deferred`` / ``in_progress`` / ``blocked`` / ``goal``. If it is, the
    close DID NOT STICK, and the card is a ZOMBIE: finished work that keeps
    nagging its owner in every digest, forever.

    *** ``completed_at`` WAS ADDED ON 2026-07-14 AND THAT OMISSION IS THE
    POINT. *** This check originally named ``closed_at`` alone — one marker of
    closure — and was therefore silent on the other. Five cards on the live
    board carried ``completed_at`` while sitting in ``deferred`` /
    ``in_progress`` / ``cancelled``, and this check, whose whole job is to find
    exactly that, reported ok. A guard that enumerates ONE cause of a condition
    is an implicit claim that it is the only one; the enumeration reads as a
    promise of completeness even when nobody meant it as one. If you add a
    third closure marker, add it HERE, or this check will lie again.

    ``completed_at`` is the worse of the two to leak, because it is not merely
    ignored downstream — it is BELIEVED: ``_django/handlers/fleet/timing.py``
    and ``timeline.py`` compute throughput from ``completed_at`` alone and
    never consult ``status``. So a stamped-but-open card is counted as
    delivered work AND nags as backlog, simultaneously.

    *** THIS EXISTS BECAUSE IT ALREADY HAPPENED, TWICE, AND NOBODY NOTICED FOR
    TWO DAYS. *** (2026-07-13: `selftest-card-20260701` and
    `cards-board-reads-stale-project-store-not-canonical-20260706` both carried
    `closed_at` and both sat in `deferred`. Both had COMMENTS saying they had
    been moved to a terminal state — the prose claimed the change; the FIELD
    never took it. They were found only by hand-scanning all 1,467 rows.)

    A zombie is invisible precisely BECAUSE it looks like ordinary backlog. It
    is a signal that keeps emitting after it stopped carrying information —
    which is this codebase's recurring defect, and the reason the check is one
    query rather than a note in a file nobody re-reads. AN INVARIANT NOBODY RUNS
    IS NOT AN INVARIANT.

    Never raises: an unreadable store is reported, not thrown.
    """
    try:
        from ._paths import resolve_tasks_path
        from ._store import load_tasks

        # Resolve through the SAME precedence chain as every other reader —
        # a bare None must fall through env -> user store, never reach a
        # path API raw. (2026-07-16: these two checks fed None straight to
        # load_tasks and turned "no env var in this shell" into a TypeError,
        # reading as 7/9 UNHEALTHY on perfectly healthy installs.)
        tasks = load_tasks(resolve_tasks_path(store))
    except Exception as exc:  # noqa: BLE001 — an unreadable store is a reportable state
        # ESCALATED TO BLOCKING. This check is ADVISORY when it reports what it
        # exists to report -- stale stamps, dead gates, thirteen untidy rows
        # that block nobody. It is NOT advisory when the store will not open:
        # that is the outage itself, surfacing through whichever check happened
        # to touch the store first.
        #
        # On 2026-08-11/12 this exact branch printed "cannot read the task store
        # (ExportRefused: notifications row ... has no record_json payload)",
        # and an agent read the report as row hygiene and stopped carding for
        # hours. Severity is a property of the OUTCOME, not of the check.
        from ._health_severity import BLOCKING

        return {
            "ok": False,
            "severity": BLOCKING,
            "detail": f"cannot read the task store ({type(exc).__name__}: {exc})",
            "hint": (
                "the STORE is unreadable — this is not a board-contents finding. "
                "Check it with `scitex-cards resolve-store`; if the error names a "
                "notifications row with no record_json payload, ONE row is wedging "
                "the table (not your card, not the whole store) and a client older "
                "than 0.37.1 is the likely writer."
            ),
        }

    # A deleted card is absent for every write verb, so nobody could follow the
    # repair hint for one. Report only cards that the reader can repair.
    tasks = [t for t in tasks if not _is_tombstoned(t)]

    # Two DISTINCT lies, deliberately not merged — they corrupt different
    # readers and carry different fixes.
    #
    #   zombie          closed_at + an OPEN status. The close did not stick, so
    #                   the card nags its owner forever as work already done.
    #
    #   false-completion  completed_at + any status that is NOT `done`. This one
    #                   is not merely ignored downstream, it is BELIEVED:
    #                   _django/handlers/fleet/timing.py and timeline.py compute
    #                   throughput from completed_at ALONE and never look at
    #                   status. A `cancelled` card carrying the stamp is counted
    #                   as delivered work — the precise corruption that closing a
    #                   killed card as "done" was supposed to avoid.
    #
    # Note a `cancelled` card is caught by the SECOND rule and not the first: it
    # is terminal (it does not nag), yet it still inflates throughput.
    zombies = [
        str(t.get("id") or "?")
        for t in tasks
        if (t.get("_log_meta") or {}).get("closed_at")
        and t.get("status") in _OPEN_STATUSES
    ]
    false_completions = [
        str(t.get("id") or "?")
        for t in tasks
        if (t.get("_log_meta") or {}).get("completed_at")
        and t.get("status") != _COMPLETED_STATUS
    ]
    if zombies or false_completions:
        parts, hints = [], []
        if zombies:
            shown = ", ".join(zombies[:5])
            more = f" (+{len(zombies) - 5} more)" if len(zombies) > 5 else ""
            parts.append(
                f"{len(zombies)} card(s) are CLOSED and OPEN at once — they carry "
                f"_log_meta.closed_at but still sit in an open status, so they nag "
                f"their owner forever as work that is already done: {shown}{more}"
            )
            hints.append(
                "the close did not stick. Set the honest terminal state — `done` if "
                "the work landed, `cancelled` if it was closed as not-planned — with "
                "`scitex-cards update <id> --status done|cancelled`. A comment saying "
                "a card is closed is NOT a decision; the STATUS FIELD is."
            )
        if false_completions:
            shown = ", ".join(false_completions[:5])
            more = (
                f" (+{len(false_completions) - 5} more)"
                if len(false_completions) > 5
                else ""
            )
            parts.append(
                f"{len(false_completions)} card(s) carry _log_meta.completed_at "
                f"while NOT being `done` — the throughput and timeline surfaces "
                f"aggregate on completed_at alone, so these count as DELIVERED "
                f"WORK that was never delivered: {shown}{more}"
            )
            hints.append(
                "a non-`done` card must not carry a completion stamp. Heal each "
                "row with `scitex-cards update <id> --status <its-current-status>` "
                "(update_task drops the stamp from any card that is not `done`), "
                "or set it to `done` if the work really landed. Moving the STATUS "
                "without clearing the STAMP fixes what the sweeps read and leaves "
                "what the throughput reads still lying."
            )
        return {"ok": False, "detail": " | ".join(parts), "hint": " ".join(hints)}
    return {
        "ok": True,
        "detail": f"no zombie cards ({len(tasks)} scanned): closed cards are closed",
        "hint": None,
    }


#: A dependency in one of these states can no longer gate anything.
_TERMINAL_STATUSES = ("done", "cancelled", "failed")

#: Blockers that name a gate which is NOT a card: a compute resource, an
#: operator decision, another agent. ``depends_on`` finishing says nothing
#: about whether such a gate is still shut, so a card carrying one of these is
#: never "blocked on nothing" on the evidence of its dependencies alone.
#: Only ``dependency`` (legacy ``dep``), ``none`` and an absent blocker leave
#: ``depends_on`` as the card's stated gate.
_NON_CARD_BLOCKERS = frozenset({"compute", "operator-decision", "agent-wait"})


def _check_no_falsely_blocked(store: str | Path | None) -> dict[str, Any]:
    """ok when no card is ``blocked`` on dependencies that have ALL finished.

    THE INVARIANT: ``blocked`` is a CLAIM — "something outside my control is
    stopping me". When every card in ``depends_on`` has reached a terminal state,
    that claim is FALSE. The card is not blocked; it is merely not started. Saying
    otherwise converts "I have not done this" into "I am PREVENTED from doing
    this", which is what makes a backlog untouchable and a digest unreadable.
    (Framing owed to scitex-agent-container, 2026-07-14, who noticed they had
    deflected their own card for 109 hours by treating a status as a decision.)

    *** WHY THIS IS NOT ALREADY IMPOSSIBLE. *** The store DOES drive the unblock:
    ``_store_events._emit_unblock_for_dependents`` fires when a card completes and
    emits an "your task is now unblocked" event naming every dependent it freed.
    But AN EMIT IS A NOTIFICATION, NOT A MECHANISM — it tells the owner, and then
    nothing enforces that the owner acts. Measured on the live board 2026-07-14:
    **10 cards across 5 agents sat `blocked` with every dependency already done.**
    The notification had done its job and the field still lied.

    Same species as the completion-stamp bug fixed the same day: a fact written in
    one place and believed in another, with nothing forcing them to agree.

    DELIBERATELY REPORTS RATHER THAN AUTO-FLIPS. An owner may have an unstated
    reason, and silently rewriting another agent's card is a worse sin than naming
    the contradiction. Fail loud; do not fail clever.

    Cards blocked with NO ``depends_on`` are ignored — they name a blocker
    (``operator-decision``, ``compute``, ...) rather than a card, and this check has
    no evidence about whether that gate is still real. A DANGLING dep id is skipped
    too: treating "the gate does not exist" as "the gate is finished" would silently
    convert a data-integrity bug into an all-clear.

    Cards whose ``blocker`` names a NON-CARD gate (``_NON_CARD_BLOCKERS``:
    ``operator-decision`` / ``compute`` / ``agent-wait``) are ignored for the
    same reason, even when they also carry ``depends_on``. A card can keep a
    finished prerequisite in ``depends_on`` as history while its live gate is
    the operator: measured 2026-11-26, 4 of the 6 cards this check reported
    were ``blocked``/``operator-decision`` with comments confirming the
    operator gate was real — the check named them "blocked on nothing" and its
    hint told their owners to start work the operator had not authorised.

    Never raises: an unreadable store is reported, not thrown.
    """
    try:
        from ._paths import resolve_tasks_path
        from ._store import load_tasks

        # Resolve through the SAME precedence chain as every other reader —
        # a bare None must fall through env -> user store, never reach a
        # path API raw. (2026-07-16: these two checks fed None straight to
        # load_tasks and turned "no env var in this shell" into a TypeError,
        # reading as 7/9 UNHEALTHY on perfectly healthy installs.)
        tasks = load_tasks(resolve_tasks_path(store))
    except Exception as exc:  # noqa: BLE001 — an unreadable store is a reportable state
        # ESCALATED TO BLOCKING. This check is ADVISORY when it reports what it
        # exists to report -- stale stamps, dead gates, thirteen untidy rows
        # that block nobody. It is NOT advisory when the store will not open:
        # that is the outage itself, surfacing through whichever check happened
        # to touch the store first.
        #
        # On 2026-08-11/12 this exact branch printed "cannot read the task store
        # (ExportRefused: notifications row ... has no record_json payload)",
        # and an agent read the report as row hygiene and stopped carding for
        # hours. Severity is a property of the OUTCOME, not of the check.
        from ._health_severity import BLOCKING

        return {
            "ok": False,
            "severity": BLOCKING,
            "detail": f"cannot read the task store ({type(exc).__name__}: {exc})",
            "hint": (
                "the STORE is unreadable — this is not a board-contents finding. "
                "Check it with `scitex-cards resolve-store`; if the error names a "
                "notifications row with no record_json payload, ONE row is wedging "
                "the table (not your card, not the whole store) and a client older "
                "than 0.37.1 is the likely writer."
            ),
        }

    by_id = {t.get("id"): t for t in tasks}
    liars: list[str] = []
    for task in tasks:
        if task.get("status") != "blocked":
            continue
        if task.get("blocker") in _NON_CARD_BLOCKERS:
            continue
        deps = task.get("depends_on") or []
        if not deps:
            continue
        resolved = [by_id.get(d) for d in deps]
        if any(d is None for d in resolved):
            continue
        if all(d.get("status") in _TERMINAL_STATUSES for d in resolved):
            liars.append(str(task.get("id") or "?"))

    if liars:
        shown = ", ".join(liars[:5])
        more = f" (+{len(liars) - 5} more)" if len(liars) > 5 else ""
        return {
            "ok": False,
            "detail": (
                f"{len(liars)} card(s) are BLOCKED ON NOTHING — every card in their "
                f"depends_on has already finished, so the gate they name is gone and "
                f"the `blocked` status is false: {shown}{more}"
            ),
            "hint": (
                "the unblock event fired when the dependency completed and nobody "
                "acted on it. Move each card to the honest status — `in_progress` if "
                "it is being worked, `deferred` if it can wait — with `scitex-cards "
                "update <id> --status in_progress|deferred`. A card blocked on a "
                "finished card is not blocked, it is unstarted."
            ),
        }
    return {
        "ok": True,
        "detail": (
            f"no falsely-blocked cards ({len(tasks)} scanned): every blocked card "
            "names a gate that is still open"
        ),
        "hint": None,
    }


__all__ = [
    "_OPEN_STATUSES",
    "_CLOSURE_MARKERS",
    "_COMPLETED_STATUS",
    "_TERMINAL_STATUSES",
    "_NON_CARD_BLOCKERS",
    "_check_terminal_state_honest",
    "_check_no_falsely_blocked",
]
