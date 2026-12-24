#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""``append_note`` — add a timestamped entry to a card's note, never replace it.

WHY THIS EXISTS. ``update_task(note=...)`` (and ``update --note``) REPLACES the
whole note. Agents use the note as a running log, so a progress line written
with ``--note`` silently deletes the history above it. Measured 2026-12-03:
two card-hygiene passes over ~30 cards wiped every touched card's earlier note
(one 526-char note became the 294-char new line), and they were recovered only
because a JSON snapshot happened to exist. Nothing reported the loss.

``append_note`` keeps the old text and adds ``[YYYY-MM-DDTHH:MMZ] <text>`` after
a blank line. The read and the write are a COMPARE-AND-SET on the card's
revision (``update_task(expected_revision=...)``), retried on a lost race, so a
concurrent writer's note is never overwritten by a stale read. Appending is safe
to replay, which is what makes the retry correct.

Other fields may ride along in the same write (``status``, ``blocker``, ...), so
"defer this card and say why" is one update, not two.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["append_note", "format_note_entry"]


def format_note_entry(text: str, stamp: str) -> str:
    """One note entry: ``[<minute-resolution UTC stamp>] <text>``."""
    return f"[{stamp}] {text.strip()}"


def _minute_stamp(iso_seconds: str) -> str:
    """``2026-12-03T01:30:12Z`` -> ``2026-12-03T01:30Z``."""
    return iso_seconds[:16] + "Z"


def append_note(
    store: str | Path | None = None,
    task_id: str | None = None,
    text: str | None = None,
    **fields,
) -> dict:
    """Append a timestamped entry to the note of ``task_id``; return the merged card.

    ``fields`` are applied in the SAME write, with ``update_task``'s semantics.
    Passing ``note`` there is refused: replacing and appending at once has no
    single meaning.

    Raises
    ------
    ValueError
        If ``task_id`` or ``text`` is empty.
    TypeError
        If ``note`` is passed in ``fields``.
    TaskNotFoundError
        If no live card matches ``task_id``.
    RevisionConflictError
        If every compare-and-set attempt lost a race.
    """
    from . import _task
    from ._store import _task_not_found, _utc_now_iso
    from ._store_errors import RevisionConflictError
    from ._store_mutate import update_task
    from ._store_single_card import CAS_ATTEMPTS, read_card_or_raise
    from ._store_target import resolve_store_target

    if not task_id:
        raise ValueError("append_note: 'task_id' is required")
    if not text or not str(text).strip():
        raise ValueError("append_note: 'text' is required")
    if "note" in fields:
        raise TypeError(
            "append_note() does not accept 'note': it APPENDS; "
            "use update_task(note=...) to replace the whole note"
        )
    entry = format_note_entry(str(text), _minute_stamp(_utc_now_iso()))
    target = resolve_store_target(None)
    for attempt in range(1, CAS_ATTEMPTS + 1):
        card, revision = read_card_or_raise(target, task_id)
        if card is None or _task._is_tombstoned(card):
            raise _task_not_found(task_id)
        previous = (card.get("note") or "").rstrip()
        note = f"{previous}\n\n{entry}" if previous else entry
        try:
            return update_task(
                store, task_id, expected_revision=revision, note=note, **fields
            )
        except RevisionConflictError:
            if attempt == CAS_ATTEMPTS:
                raise
    raise AssertionError("unreachable: CAS loop exits by return or raise")


# EOF
