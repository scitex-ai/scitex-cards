#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI verbs for the self-consuming board loop: ``next`` and ``watch``.

P3b + P3d (lead-approved 2026-06-12). Two verbs together realize the
fleet's central-command loop:

  scitex-cards next [--mine|--assignee X] [--auto-claim] [--json]
    The single canonical "what to pick up next" predicate, used by
    every agent's harness on wake. See ``_next.next_task`` for the
    filter + sort rules.

  scitex-cards watch --push [--interval N] [--once]
    The push side: polls the store, detects new/commented/changed
    tasks, POSTs ``/v1/turn`` to the owning agent's a2a port. See
    ``_wake_watcher`` for the wire shape + debounce.

Both are registered via :func:`register` from ``_main.py`` like the
other sub-modules in this package.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import sys

import click

from .._comment_ids import stamp_comment_id
from ._compat import spec_command_kwargs


def register(main: click.Group) -> None:
    """Attach the ``next`` and ``watch`` verbs to the root group."""
    main.add_command(next_cmd)
    main.add_command(watch_cmd)


@click.command(
    "next",
    **spec_command_kwargs(
        summary="Print the next runnable task for an agent (single canonical predicate).",
        description=(
            "Used by every agent's harness on wake: pick the top task, "
            "flip to in_progress, work it, comment progress, mark done. "
            "See the 'agent self-consumption loop' sub-skill (32) for "
            "the 7-step pattern.",
        ),
        examples=(("{prog} next --mine --json", "Pick my next task, as JSON."),),
    ),
)
@click.option(
    "--assignee",
    default=None,
    help="Agent name to filter on. Mutually exclusive with --mine.",
)
@click.option(
    "--mine",
    "use_mine",
    is_flag=True,
    help="Filter on SCITEX_CARDS_AGENT_ID env var.",
)
@click.option(
    "--project",
    default=None,
    help="Scope to one project.",
)
@click.option(
    "--auto-claim",
    is_flag=True,
    help=(
        "ATOMIC: also flip status to 'in_progress' + stamp a "
        "'starting (auto-claim)' comment in one write. Race-free for "
        "parallel agents on the same queue."
    ),
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    help="Emit the full task dict as JSON (machine consumption).",
)
def next_cmd(
    assignee: str | None,
    use_mine: bool,
    project: str | None,
    auto_claim: bool,
    as_json: bool,
) -> None:
    """Print the next runnable task for an agent."""
    from .._model import load_tasks
    from .._next import next_task
    from .._paths import resolve_tasks_path

    if assignee and use_mine:
        raise click.ClickException("Pass --assignee OR --mine, not both.")
    if use_mine:
        env = os.environ.get("SCITEX_CARDS_AGENT_ID")
        if not env:
            raise click.ClickException(
                "--mine needs SCITEX_CARDS_AGENT_ID to be set in the env."
            )
        assignee = env

    path = resolve_tasks_path(None)
    taken: set[str] = set()
    while True:
        tasks = [t for t in load_tasks(path) if t.get("id") not in taken]
        pick = next_task(tasks, assignee=assignee, project=project)
        if not auto_claim or pick.task is None:
            break
        if _auto_claim(path, pick.task, assignee=assignee or "<unknown>"):
            break
        # Another agent took it in between: read the board again, pick the next.
        taken.add(pick.task["id"])

    if pick.task is None:
        if as_json:
            click.echo(json.dumps({"task": None, "candidate_count": 0}))
        else:
            click.echo(
                f"# no runnable task for assignee={assignee!r}"
                f"{(' project=' + project) if project else ''}",
                err=True,
            )
        sys.exit(1)

    if as_json:
        click.echo(json.dumps(pick.task, default=str))
    else:
        prio = pick.task.get("priority")
        prio_str = f"#{prio}" if isinstance(prio, int) else "—"
        deadline = pick.task.get("deadline") or "—"
        click.echo(
            f"{pick.task['id']} | {prio_str} | "
            f"{pick.task.get('title', '')} | {deadline}"
        )


def _auto_claim(path, picked: dict, *, assignee: str) -> bool:
    """Claim ``picked`` (in_progress + a starting comment); False if it is taken.

    The card is held in the database while it is compared with what was picked
    and written, so of several agents that picked it exactly one gets True, on
    whatever host. Comparing the activity as well as the status matters: a card
    in progress is runnable too, for the agent that resumes it.
    """
    from .._store_card_lock import card_lock
    from .._store_single_card import read_card_or_raise, write_card_or_raise
    from .._store_target import resolve_store_target
    from .._task import _is_tombstoned

    task_id = picked["id"]
    target = resolve_store_target(None)
    now = _dt.datetime.now(_dt.timezone.utc).isoformat()
    with card_lock(path, task_id, one_card=True):
        card, revision = read_card_or_raise(target, task_id)
        if (
            card is None
            or _is_tombstoned(card)
            or any(card.get(k) != picked.get(k) for k in ("status", "last_activity"))
        ):
            return False
        card["status"] = "in_progress"
        card["comments"] = [
            *(card.get("comments") or []),
            stamp_comment_id(
                {
                    "ts": now,
                    "author": assignee,
                    "text": f"starting (auto-claim by {assignee})",
                }
            ),
        ]
        card["last_activity"] = now
        write_card_or_raise(
            target,
            card,
            expected_revision=revision,
            # Auto-claim compares and updates only the picked card.
            check_store_payloads=False,
        )
    return True


@click.command(
    "watch",
    **spec_command_kwargs(
        summary="Watch the task store and POST /v1/turn to the owning agent on change.",
        description=(
            "Wakes on new/commented/status-changed tasks (the push side "
            "of the self-consuming board loop). Pairs with `next` (the "
            "pull side) — see the 'agent self-consumption loop' "
            "sub-skill (32).",
        ),
        examples=(
            ("{prog} watch --push --interval 2", "Poll every 2s and push wakes."),
        ),
    ),
)
@click.option(
    "--push",
    is_flag=True,
    default=True,
    help=(
        "Forward wakes to each owning agent's a2a /v1/turn. (Reserved "
        "off-by-default mode is planned for dry-run / logging-only.)"
    ),
)
@click.option(
    "--interval",
    "interval_s",
    type=float,
    default=30.0,
    show_default=True,
    help=(
        "Polling interval in seconds. Clamped up to a 10s hard floor — a "
        "sub-floor value (e.g. --interval 2) death-spiraled the fleet on "
        "2026-07-08 and is now rejected with a loud warning."
    ),
)
@click.option(
    "--min-wake-interval",
    "min_wake_interval_s",
    type=float,
    default=30.0,
    show_default=True,
    help="Per-agent debounce window in seconds.",
)
@click.option(
    "--once",
    is_flag=True,
    help="Run a single diff tick and exit (handy for tests).",
)
def watch_cmd(
    push: bool,
    interval_s: float,
    min_wake_interval_s: float,
    once: bool,
) -> None:
    """Drive the wake-watcher loop."""
    from .._paths import resolve_tasks_path
    from .._wake_watcher import (
        WatcherState,
        clamp_interval,
        run_watcher_forever,
        run_watcher_once,
    )
    from ._store_guard import refuse_unconfigured_store

    # BEFORE `--once` as well as before the forever loop. A watcher's failure is
    # quieter than a board's and therefore worse: it does not show anyone wrong
    # data, it WATCHES THE WRONG FILE and wakes nobody. Nothing renders, nothing
    # errors, and the only symptom is that agents stop being woken -- which is
    # indistinguishable from a quiet board, which is what the fleet mostly is.
    #
    # --once gets the same treatment because a single tick against the wrong
    # store reports "no wakes" just as confidently as a correct one, and it is
    # the mode a human runs when checking whether the watcher is healthy.
    refuse_unconfigured_store()

    # Enforce the anti-spiral floor at the CLI boundary too, so the loud
    # warning fires for an interactive operator, not only inside the loop.
    interval_s = clamp_interval(interval_s)

    path = resolve_tasks_path(None)
    if once:
        state = WatcherState()
        # First tick seeds; second tick reports any changes that landed
        # in between (rare in --once mode; useful for the test path).
        wakes = run_watcher_once(
            path,
            state,
            min_wake_interval_s=min_wake_interval_s,
            post=push,
        )
        for w in wakes:
            click.echo(f"WAKE {w.agent} {w.trigger_kind} {w.task_id} :: {w.summary}")
        return
    click.echo(
        f"[scitex-cards] watch --push tracking {path} "
        f"(interval={interval_s}s, debounce={min_wake_interval_s}s)",
        err=True,
    )
    run_watcher_forever(
        path,
        interval_s=interval_s,
        min_wake_interval_s=min_wake_interval_s,
    )


# EOF
