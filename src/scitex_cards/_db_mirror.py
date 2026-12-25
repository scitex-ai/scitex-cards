#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INCREMENTAL dual-write mirror: touch only the cards that actually changed.

WHY THIS EXISTS (measured on the live 1,365-card board, 2026-07-12):

    uncontended card write : 16.31 s
      of which the mirror  :  8.69 s      <- MORE THAN HALF

S1 shipped a FULL REBUILD: ``DELETE FROM`` every doc-owned table, then re-insert
all 1,365 tasks + 3,043 comments + edges + roles. On EVERY card write. I argued
that was fine because I measured the rebuild at 1.24 s that morning and called it
noise. It is 8.69 s now — the cost grows with the board, and it more than DOUBLES
the very stall the store migration exists to remove. It also doubles the
CRITICAL SECTION, which doubles the convoy for every other writer.

The full rebuild was chosen for a real reason: ``_save_doc_unlocked`` receives the
whole doc and does NOT know which card changed. This module answers that question
without needing the caller to tell it — it hashes each card and compares against
the hashes it stored last time. A typical write touches ONE card, so it does ONE
upsert instead of five thousand statements.

    reading every existing hash : one SELECT (~10 ms on 1,365 rows)
    hashing the doc            : pure Python, ~50 ms
    upserting the delta        : ~1 row

CORRECTNESS NOTES — the two ways this could quietly corrupt the mirror:

1. ``messages`` is NOT ours. It is derived from the threads.json SIDECAR, not from
   the doc. S1 nearly deleted every DM thread on every card write by rebuilding it;
   :data:`_db_bootstrap._DOC_CLEAR_ORDER` excludes it and so must we. A table must
   be owned by exactly the file that produces it.

2. A card leaves the mirror ONLY when a caller NAMES it (the explicit
   ``deleted_ids`` handed down from ``delete_task``) — NEVER by inferring deletion
   from a card's mere absence in the doc. Inference-from-absence is precisely what
   let a stale document wipe live cards on 2026-07-20; it is deleted, not guarded
   (see the reconcile loop below). The explicit path is a deliberate single-card
   verb with ``restore_task`` as its Undo, so it cannot mass-wipe from a stale read.

The hashes live in their own table (``mirror_hashes``), created on demand. If it
is missing or empty — a fresh DB, or one bootstrapped by the old full-rebuild
path — we fall back to a full rebuild ONCE and populate it. So this is safe to
deploy against an existing DB with no migration step.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # annotations only -- no driver is imported at runtime
    from ._backend_connect import StoreConnection

from collections.abc import Collection
from pathlib import Path

from ._db_bootstrap import (
    _insert_users,
    _rebuild_from_doc,
)
from ._db_freshness import stamp_store_provenance

# RE-EXPORTS, and they are load-bearing rather than tidiness. `_write_card` is
# reached as `_db_mirror._write_card` from cardsync/__init__.py, cardsync/_pg.py,
# `_store_mutate`'s refusal message and a test that resolves the attribute to
# prove that message names a door that opens. The split below must be invisible
# to every one of them, which is the same standard the `_store_write` split met
# when it came out of `_model`. `_HASH_DDL` and `_drop_card_rows` are unused in
# THIS module and kept deliberately: they were importable here before the move.
from ._mirror_hashes import (  # noqa: F401
    _HASH_DDL,
    HASH_TABLE,
    _card_hash,
    _existing_hashes,
    _section_hash,
)
from ._mirror_rows import _delete_card, _drop_card_rows, _write_card  # noqa: F401
from ._mirror_rows import hold_card_rows

# Shape-agnostic row access. psycopg's dict_row is a real dict and raises
# KeyError on a positional index, and since #693 open_db can hand this
# module a PostgreSQL connection. _schema_probe imports nothing from this
# package, so a module-level import here cannot cycle.
from ._schema_probe import _sole_value

#: Sections of the doc that are NOT per-card. They change rarely, so they get one
#: hash each and are only rebuilt when that hash moves.
#:
#: ``inboxes`` IS DELIBERATELY ABSENT, for exactly the reason ``messages`` is
#: absent from :data:`_db_bootstrap._DOC_CLEAR_ORDER`: A TABLE IS OWNED BY
#: EXACTLY THE THING THAT PRODUCES IT, and since #780 the thing that produces
#: ``notifications`` is the delivery rail (``_inbox_postgres``), not this
#: document.
#:
#: While it was listed here, an ORDINARY CARD WRITE rebuilt the live rail:
#: :func:`_sync_sections` issues ``DELETE FROM notifications`` and re-inserts
#: from ``doc["inboxes"]`` through :func:`_db_sections._insert_notifications`,
#: which writes NINE of the table's THIRTEEN columns. ``msg_id`` (the exact DM
#: dedupe key), ``pushed_at`` and ``confirmed_at`` (the delivery receipts) were
#: therefore ERASED, and ``seq`` — the arrival order the drain and the ack both
#: order by — was re-issued from ``nextval`` in ``ts, id`` order, silently
#: RENUMBERING the queue. Nothing failed while it happened.
#:
#: The trigger was not rare either: the section hash moves whenever any
#: notification row changes, and ``seen`` is overlaid into the exported record,
#: so every poll made the next unrelated ``add_task`` rebuild the rail.
#:
#: ``_migrate_v7_to_v8`` predicted this in writing — "that DELETE must be
#: neutralised in the same change that flips the writers, or the migration turns
#: a dead mirror into a silent deletion trigger". The writers flipped in #780
#: and the DELETE was not neutralised. This is that neutralisation.
#:
#: The export still EMITS ``inboxes`` (the backup rail in ADR-0010 must contain
#: the notifications); it is only the write-back that no longer owns them.
#: ``users`` IS NOW ABSENT TOO, and for the identical reason — the registry
#: acquired a live producer (``_db_users.save_users_rows``), so the document
#: write-back must stop owning it. A TABLE IS OWNED BY EXACTLY THE THING THAT
#: PRODUCES IT.
#:
#: While it was listed here the gate was harmless ONLY because the table was
#: empty, and it was a fixed point rather than a safe design: an empty table
#: makes ``_db_export`` omit the key entirely (``if users:``), so every doc
#: hashed as ``None``, matched the stored ``hash(None)``, and never rebuilt.
#: The first real registration breaks that, and then the gate compares a
#: WRITER'S DOCUMENT SNAPSHOT against the last one — never against the table:
#:
#:   t1  targeted write   -> users = [u1];  stored hash still hash(None)
#:   t3  writer w/ fresh doc -> mismatch -> rebuild [u1], stores hash([u1])
#:   t4  writer w/ doc from BEFORE t1 (no users key)
#:       -> hash(None) != hash([u1]) -> DELETE FROM users; DELETE FROM
#:          user_names; _insert_users(conn, None) -> 0 rows -> REGISTRY GONE
#:
#: Any process holding a document older than a registration silently deletes
#: the registry on its next ORDINARY CARD WRITE. ``touch_user`` is the
#: liveness heartbeat, so ``last_seen`` moves the section hash constantly and
#: keeps this path hot rather than rare.
#:
#: The tuple is now EMPTY, which makes :func:`_sync_sections` a no-op. It is
#: left in place rather than deleted because its callers and its recorded
#: history are the documentation for why neither section may come back.
_SECTION_KEYS = ()


def _store_has_no_task_rows(conn: StoreConnection) -> bool:
    """True when the ``tasks`` table holds no rows at all.

    Decides whether a guarded first write (no hash table yet) may take the
    incremental path: on an empty store every per-row guard is evaluable and
    there is nothing a rebuild could clobber. A presence probe, not a count —
    the answer is boolean and a count would invite a threshold.
    """
    return conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() is None


def mirror_doc_incremental(
    doc: dict,
    db_path: str | Path,
    *,
    conn: StoreConnection | None = None,
    store_path: str | Path | None = None,
    deleted_ids: list[str] | None = None,
    touched_ids: list[str] | None = None,
    expected_revision: int | None = None,
    expected_revisions: dict[str, int] | None = None,
    absent_ids: Collection[str] | None = None,
) -> dict:
    """Mirror ``doc`` by writing ONLY what changed. Raises on failure.

    Returns a summary: ``{"changed": n, "removed": n, "unchanged": n, "full": bool}``.
    ``full`` is True when it fell back to a full rebuild (first run on a DB that
    has no hash table yet). A refused compare-and-set adds ``revision_skipped``
    -- a LIST OF CARD IDS, never a count, because a caller who cannot name the
    row it lost cannot retry it and must re-read the whole batch every round.

    ``expected_revision`` makes the ONE write a compare-and-set. It REQUIRES
    exactly one changed row and is refused on the first-run full rebuild: a guard
    that cannot name the row it guarded is not a guard.

    ``expected_revisions`` is the same guard for SEVERAL rows by id — the
    tombstone verb's shape, where one guarded row travels with unguarded
    ref-scrubs in a single atomic batch. Every guarded id must be among the
    rows this write touches; a guard that is never evaluated is refused, not
    carried. ``absent_ids`` is the create-side twin: those ids are inserted
    ONLY if no row holds them, otherwise the write reports
    ``revision_skipped`` with the winner's revision. Absence-guarded ids are
    always visited, even when their content is unchanged — an unchanged hash
    against a present row is exactly the identical-content retry, and it must
    refuse rather than pass silently.

    A refused guarded batch changes NOTHING: the mirror rolls back instead of
    committing, so a guarded row's refusal also unwinds the unguarded siblings
    that travelled with it. The summary still reports ``revision_skipped`` /
    ``revision_found`` per losing id so the caller can re-read and retry.

    A REFUSED WRITE MUST NOT HAVE ITS HASH RECORDED -- the subtle half. Stamping a
    refused card's NEW hash would make the retry that a refusal invites compute
    that same hash, be judged unchanged, and write nothing, forever, silently. So
    hashes are recorded for cards actually WRITTEN.

    ``store_path`` is the canonical YAML this doc was just written to. Pass it and
    the mirror stamps its provenance (path + mtime + size + card count) inside the
    SAME transaction as the rows — so "the data" and "which YAML the data came
    from" can never disagree. WITHOUT it the mirror is unstamped, and the S2 read
    guard REFUSES an unstamped DB rather than assume it is current: a mirror that
    cannot say which store it reflects is a photograph with no date on it.

    ``deleted_ids`` are ids a caller (``delete_task``) INTENTIONALLY removed and
    wants gone from the mirror. Reconcile never infers a delete from a card's
    absence — that inference is the wipe class this module refuses (see the loop
    below) — so an explicit single-card verb names what it removed and the mirror
    drops exactly those rows. ``None``/empty on every ordinary write.

    ``touched_ids`` IS THE MISSING HALF OF THAT SAME ARGUMENT. ``deleted_ids``
    exists because absence is not intent; ``touched_ids`` exists because
    DIFFERENCE IS NOT INTENT EITHER. Without it, ``changed`` below means "every
    card whose content differs from the database" — which silently includes
    "somebody else changed this card and I am holding an old copy". The mirror
    then faithfully writes the caller's stale version over the other agent's
    committed one, and both callers are told their write succeeded.

    Measured on the live board 2026-08-10 by figrecipe: a ``complete_task`` that
    RETURNED ``status=done`` was later found back at ``status=blocked``, reverted
    by writes to unrelated cards. Their conclusion — "there is no batching
    discipline a caller can adopt to avoid it" — is correct, because the
    competing writes come from a different process holding a different lock (the
    store lock is an ``fcntl.flock`` on a per-container FILE while the cards live
    in shared PostgreSQL).

    So a caller that knows which card it touched names it, and cards it did not
    touch are never written — the concurrent update survives regardless of who
    holds which lock. ``None`` keeps the old whole-document behaviour, so verbs
    convert one at a time rather than on a flag day.

    THIS IS NOT A LOCK AND DOES NOT PRETEND TO BE. Two callers naming the SAME
    card are kept apart by :func:`scitex_cards._store_card_lock.card_lock`.

    Raises deliberately, like :func:`_db_bootstrap.mirror_doc` — the POLICY for a
    failed mirror (never break the user's write, never be silent) lives in
    :mod:`_dual_write`, not in the primitive.
    """
    own_conn = False
    if conn is None:
        # The transaction that already holds these cards, if a verb opened one
        # (`_store_card_lock.card_lock`). Its commit below is what releases them.
        from ._store_card_lock import held_connection_for_write

        conn = held_connection_for_write(str(db_path))
    if conn is None:
        own_conn = True
        # open_db (NOT a bare driver connect) — it runs the client-version
        # gate AND init_schema, so a fresh DB has its tables. The old mirror
        # got this for free via _db_bootstrap; doing it by hand dropped it, and
        # the dual-write tests caught the missing tables. Fail-loud worked: the
        # mirror shouted instead of silently writing nothing.
        from ._db import open_db

        conn = open_db(db_path)
    assert conn is not None

    try:
        tasks = doc.get("tasks") if isinstance(doc, dict) else None
        cards = [c for c in (tasks or []) if isinstance(c, dict) and c.get("id")]

        def _stamp() -> None:
            # Record WHICH STORE this database is the database of, in the same
            # transaction as the rows. The identity is the store's resolved path
            # (post-cutover, the database's own $SCITEX_STORE_DSN path); the
            # ownership guard compares it before every write.
            if store_path is not None:
                stamp_store_provenance(conn, store_path)

        prior = _existing_hashes(conn)

        # FIRST RUN (or a DB bootstrapped by the old full-rebuild path): we have
        # no hashes to diff against, so do the full rebuild ONCE and record them.
        # This is what makes the change safe to deploy with no migration step.
        if not prior:
            # A FULL REBUILD CANNOT HONOUR A PER-ROW GUARD -- it rewrites every
            # card from the caller's doc. Silently ignoring the guard would be the
            # worst outcome available: the caller believes they hold a
            # compare-and-set on one row while the whole board is overwritten from
            # their snapshot, which is the failure the guard exists to prevent.
            # Only the tests found this; reading did not.
            #
            # The ONE exception: a guarded write against an EMPTY store. There
            # is nothing to clobber, so the rebuild's DELETE is a no-op — but
            # the rebuild does not EVALUATE guards either, so the write takes
            # the incremental path below instead (with prior == {}, every doc
            # card counts as changed and each guard is checked by
            # _write_card). Without this the first-EVER guarded write always
            # failed with "mirror once without the guards", and concurrent
            # first writers would last-writer-win whole tables at each other
            # instead of arbitrating on the PRIMARY KEY.
            #
            # ONLY the new mapping/absence forms take this path. The scalar
            # form keeps its pinned refusal even on an empty store
            # (test__update_task_compare_and_set pins the ValueError): its
            # callers predate this branch and their contract is byte-identical
            # refusal, not a re-evaluated one.
            _any_new_guard = expected_revisions is not None or absent_ids
            if _any_new_guard and _store_has_no_task_rows(conn):
                pass  # fall through to the incremental path
            else:
                if expected_revision is not None:
                    raise ValueError(
                        "expected_revision cannot be honoured on a first-run full "
                        "rebuild (no hash table yet, so every card is rewritten from "
                        "this doc). Mirror once without the guard, then retry."
                    )
                if expected_revisions is not None or absent_ids:
                    raise ValueError(
                        "row guards cannot be honoured on a first-run full rebuild "
                        "(no hash table yet, so every card is rewritten from this "
                        "doc). Mirror once without the guards, then retry."
                    )
                summary = _rebuild_from_doc(conn, doc)
                conn.executemany(
                    f"INSERT INTO {HASH_TABLE}(task_id, hash) VALUES (?, ?)"
                    f" ON CONFLICT(task_id) DO UPDATE SET hash = excluded.hash",
                    [(str(c["id"]), _card_hash(c)) for c in cards],
                )
                _remember_sections(conn, doc)
                _stamp()
                conn.commit()
                summary.update(
                    {"changed": len(cards), "removed": 0, "unchanged": 0, "full": True}
                )
                return summary

        now_hashes = {str(c["id"]): _card_hash(c) for c in cards}
        by_id = {str(c["id"]): c for c in cards}

        changed = [i for i, h in now_hashes.items() if prior.get(i) != h]

        # DIFFERENCE IS NOT INTENT. `changed` above means "differs from the
        # database", which silently includes "somebody else changed this card
        # and I hold an old copy" — so a caller writing card A re-asserts its
        # stale copy of card B over another agent's committed change, and both
        # are told they succeeded.
        #
        # A caller that KNOWS what it touched narrows the write to that. Cards it
        # did not touch are never written, so a concurrent update to them
        # survives no matter who holds which lock — which matters because the
        # store lock is an fcntl.flock on a per-container FILE while the cards
        # live in shared PostgreSQL, i.e. it excludes nobody across agents.
        #
        # The intersection with `changed` is deliberate rather than replacing it:
        # naming a card whose content did NOT change must still write nothing, so
        # a caller cannot manufacture a no-op write into a clobber by over-
        # declaring. Symmetric with `deleted_ids`, which likewise names intent
        # rather than inferring it from the document.
        if touched_ids is not None:
            wanted = {str(i) for i in touched_ids}
            changed = [i for i in changed if i in wanted]

        # RECONCILE INSERTS AND UPDATES. IT NEVER *INFERS* A DELETE FROM ABSENCE.
        # (Explicit, caller-named deletes are a separate, deliberate path — see
        # the `deleted_ids` loop after the changed-writes below.)
        #
        # This loop used to end with:
        #
        #     removed = [i for i in prior if i not in now_hashes]
        #     for tid in removed:
        #         _delete_card(conn, tid)
        #
        # A document that merely LACKED a card therefore destroyed it. That is
        # not a hypothetical reading of the code — it is the mechanism that
        # removed the same 16 cards twice on 2026-07-20, twenty minutes apart:
        # every card created that day and nothing older, because a writer
        # holding a document read BEFORE they existed wrote it back, and the
        # diff called them "removed". Restoring only fed the loop; the second
        # loss happened with no test suite running at all.
        #
        # Operator ruling: 「一度データベースに入ったものって消さないほうがいい
        # んじゃないですか」 — once something has entered the database, better
        # never to delete it.
        #
        # DELETED RATHER THAN GUARDED, deliberately. A guarded delete is one
        # bug away from firing again, and this store has now been destroyed by
        # three different callers reaching the same delete. Guarding the door
        # teaches the next caller nothing; removing it ends the class. Absence
        # from a document is not evidence of deletion — it is far more often
        # evidence of a stale read.
        #
        # Deliberate consequence: a card genuinely deleted elsewhere is no
        # longer propagated here, so rows accumulate. That is the trade the
        # ruling makes, and it is the right one — unbounded growth is a
        # storage cost, and this was data loss.
        if expected_revision is not None and expected_revisions is not None:
            raise ValueError(
                "expected_revision and expected_revisions cannot be combined: "
                "the scalar form guards the one row this write touches, the "
                "mapping form guards several by id. Pass one or the other."
            )
        absent_set = {str(i) for i in (absent_ids or [])}
        if expected_revision is not None and absent_set:
            raise ValueError(
                "expected_revision and absent_ids cannot be combined: "
                "at-revision and absence are different assertions, and the "
                "scalar form guards the one row this write touches. Pass one "
                "or the other."
            )
        if expected_revision is not None and len(changed) != 1:
            raise ValueError(
                f"expected_revision guards exactly one row, but this write would "
                f"touch {len(changed)}: {sorted(changed)!r}. Name the single card "
                f"via touched_ids, or omit expected_revision for last-writer-wins."
            )
        if expected_revisions is not None:
            # A guard on a row this write does not touch would be SILENTLY
            # UNASSERTED — the loop below only visits `changed`, so the caller
            # would hold a guarantee that was never checked. Refuse rather
            # than carry an unchecked guard.
            unvisited = [t for t in expected_revisions if t not in changed]
            if unvisited:
                raise ValueError(
                    f"expected_revisions names rows this write does not touch: "
                    f"{sorted(unvisited)!r}. A guard that is never evaluated is "
                    f"not a guard — narrow it to the rows being written."
                )
            overlap = [t for t in expected_revisions if t in absent_set]
            if overlap:
                raise ValueError(
                    f"rows cannot be both at-revision-guarded and "
                    f"absence-guarded: {sorted(overlap)!r}. Absence and "
                    f"at-revision are different assertions about the same row."
                )
        if absent_set:
            # Absence-guarded rows MUST be visited even when their content did
            # NOT change: an unchanged hash means "identical to the mirror",
            # and the mirror may hold exactly the row this create asserts is
            # absent (identical-content retry). Skipping the visit would turn
            # that into a silent pass; visiting evaluates the guard, which
            # refuses with the winner's revision as it should. A guard on an id
            # with no payload in this doc names nothing insertable — refuse.
            no_payload = sorted(t for t in absent_set if t not in by_id)
            if no_payload:
                raise ValueError(
                    f"absent_ids names rows with no card in this write: "
                    f"{no_payload!r}. An absence guard rides on the create it "
                    f"fences — pass the card being created, not a bare id."
                )
            changed = changed + [t for t in absent_set if t not in changed]

        # `written`, never `changed` -- see the docstring. A refused card was NOT
        # written, and stamping its hash would strand it permanently.
        written: list[str] = []
        refused: list[str] = []
        found: dict[str, int | None] = {}
        # All rows first and sorted; the WRITES keep the order of the document.
        hold_card_rows(conn, [*changed, *map(str, deleted_ids or [])])
        for tid in changed:
            row_guard = (
                expected_revisions.get(tid)
                if expected_revisions is not None
                else expected_revision
            )
            counts = _write_card(
                conn,
                by_id[tid],
                expected_revision=row_guard,
                expect_absent=(tid in absent_set),
            )
            if counts.get("revision_skipped"):
                refused.append(tid)
                found[tid] = counts.get("revision_found")
                continue
            written.append(tid)

        if written:
            conn.executemany(
                f"INSERT INTO {HASH_TABLE}(task_id, hash) VALUES (?, ?)"
                f" ON CONFLICT(task_id) DO UPDATE SET hash = excluded.hash",
                [(tid, now_hashes[tid]) for tid in written],
            )

        # EXPLICIT, CALLER-NAMED deletes — the ONE way a row leaves the mirror.
        # `delete_task` passes the id it intentionally removed and the mirror
        # drops exactly that row. This is categorically NOT the absence-inference
        # the ruling above forbids: the id is named by a deliberate single-card
        # verb (Undo = restore_task), not guessed from a document that merely
        # lacks it, so it cannot mass-wipe from a stale read.
        removed = [tid for tid in (deleted_ids or []) if tid in prior]
        for tid in deleted_ids or []:
            _delete_card(conn, tid)

        # Non-card sections: one hash each, rebuilt only when they actually move.
        _sync_sections(conn, doc)

        # ALWAYS stamp, even when nothing changed. The YAML was just rewritten, so
        # its mtime moved whether or not any card did; an unrefreshed stamp would
        # make an ACCURATE mirror look stale and send every reader back to the
        # 830 ms YAML parse. Freshness is about the FILE, not about the delta.
        _stamp()

        if refused:
            # A refused guarded batch changes NOTHING — not even the rows whose
            # own guards passed. A half-applied guarded write (guarded row
            # refused, unguarded siblings committed) would leave the caller
            # holding a guarantee over a batch that only partly landed, and the
            # committed siblings would be invisible to the retry the refusal
            # invites. This changes no existing caller: the scalar form guards
            # exactly one row, so a refusal there means `written` is empty and
            # a rollback commits the same nothing a commit would; unguarded
            # batches never refuse at all.
            conn.rollback()
        else:
            conn.commit()
        summary = {
            # `written`, not `changed`: a card the compare-and-set refused was a
            # candidate, not a change, and counting it would tell the caller their
            # write landed.
            "changed": len(written),
            # Reconcile still never INFERS a delete; this counts only the
            # explicit, caller-named removals (0 on an ordinary write).
            "removed": len(removed),
            "unchanged": len(cards) - len(written),
            "full": False,
        }
        if refused:
            # IDS, NOT A COUNT. A reconciler retries the losers; one that knows
            # only HOW MANY it lost must re-read the whole batch every round,
            # which gives back most of what a per-row guard was for.
            summary["revision_skipped"] = refused
            # ...and what the store actually holds, so the caller can log the gap
            # without a second query. `None` means the row was absent entirely,
            # which is a different failure from losing a race.
            summary["revision_found"] = found
        return summary
    except Exception:
        conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def _section_key(name: str) -> str:
    return "__section__:%s" % name


def _remember_sections(conn: StoreConnection, doc: dict) -> None:
    conn.executemany(
        f"INSERT INTO {HASH_TABLE}(task_id, hash) VALUES (?, ?)"
        f" ON CONFLICT(task_id) DO UPDATE SET hash = excluded.hash",
        [(_section_key(k), _section_hash(doc.get(k))) for k in _SECTION_KEYS],
    )


def _sync_sections(conn: StoreConnection, doc: dict) -> None:
    """Rebuild ``users`` only when its section changed.

    A whole-section table (no per-row identity we can diff cheaply), so it keeps
    the delete-and-reinsert shape — but pays it only when it has actually moved,
    instead of on every card write.

    ``notifications`` USED TO BE REBUILT HERE AND MUST NEVER BE AGAIN. See
    :data:`_SECTION_KEYS` for the measurement: the reinsert wrote 9 of 13
    columns, so an unrelated card write erased the delivery receipts and
    renumbered the queue. The rail owns that table now.
    """
    for key in _SECTION_KEYS:
        want = _section_hash(doc.get(key))
        row = conn.execute(
            f"SELECT hash FROM {HASH_TABLE} WHERE task_id = ?", (_section_key(key),)
        ).fetchone()
        if row and _sole_value(row) == want:
            continue
        conn.execute("DELETE FROM user_names")
        conn.execute("DELETE FROM users")
        _insert_users(conn, doc.get("users"))
        conn.execute(
            f"INSERT INTO {HASH_TABLE}(task_id, hash) VALUES (?, ?)"
            f" ON CONFLICT(task_id) DO UPDATE SET hash = excluded.hash",
            (_section_key(key), want),
        )


__all__ = [
    "HASH_TABLE",
    "mirror_doc_incremental",
]

# EOF
