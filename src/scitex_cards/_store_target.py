#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Resolve the store TARGET without assuming it is a filesystem path.

WHY THIS IS NOT IN ``_db.resolve_db_path``. That function is typed ``-> Path``
and every one of its callers expects a ``Path``, so it cannot represent a
``postgresql://`` URL. What it does instead is worse than failing::

    SCITEX_STORE_DSN=postgresql://host/db  ->  Path("postgresql:/host/db")

a RELATIVE path, silently, with no error. A store URL that resolves to a path
is not a slightly-wrong answer -- it is a different store, and the caller then
creates an empty database file at that name and reports a healthy, empty board.
That is the two-stores-both-look-healthy failure this package already has scar
tissue from.

Measured 2026-07-31: the ``_backend_connect`` seam and its paramstyle layer were
implemented and tested, and NOTHING in the package imported them -- every read
and write opened a local file directly. Path resolution was the reason. Until
the resolver could carry a URL, no call site could reach the server no matter
what else was ported, which made this the smallest change that unblocked the
rest.

This module deliberately does NOT change ``resolve_db_path``. Callers that
genuinely need a filesystem path (snapshots, backups, the on-disk health
probes) keep using it; callers that can address either backend take
:func:`resolve_store_target` and hand the result to ``_backend_connect.connect``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import NoReturn

from ._db import DEFAULT_DB_FILENAME, ENV_STORE_DSN, PKG_SHORT
from ._store_url import backend_of, is_postgres_url

__all__ = [
    "StoreConfigInvalid",
    "StoreTargetIsNotAPath",
    "StoreTargetNotConfigured",
    "TIER_CONFIG",
    "TIER_DEFAULT",
    "TIER_ENV",
    "TIER_EXPLICIT",
    "TIER_SHARED",
    "config_store_target",
    "database_for",
    "refuse_zero_config_default",
    "require_configured_store_target",
    "resolve_plugin_target",
    "resolve_store_target",
    "resolve_store_backend",
    "resolve_store_tier",
    "require_db_path",
    "store_label",
]

#: Which tier of the precedence chain answered. Returned by
#: :func:`resolve_store_tier` so a caller can tell "somebody CHOSE this store"
#: from "nobody configured one and we invented a filename".
#:
#: THE DISTINCTION IS THE WHOLE POINT AND IT COST A WEEK. `resolve_store_target`
#: answers the same TYPE for all four tiers -- a string -- so a deployment that
#: never had a DSN and one that LOST its DSN are indistinguishable to every
#: caller. Measured 2026-08-09: the operator's board ran with no
#: ``SCITEX_STORE_DSN``, fell to ``TIER_DEFAULT``, and served a local store
#: frozen on 2026-08-02 for a week -- rendering perfectly, raising nothing,
#: while the fleet wrote to PostgreSQL. His words: "NO SILENT FALLBACKS, it is
#: always the cause of troubles".
TIER_EXPLICIT = "explicit"
TIER_SHARED = "shared"
TIER_ENV = "env"
TIER_CONFIG = "config"
TIER_DEFAULT = "default"


class StoreTargetIsNotAPath(ValueError):
    """The resolved store is a URL, and the caller demanded a filesystem path.

    Raised instead of returning a mangled ``Path`` so the failure is loud at the
    call site that cannot cope, rather than silent at a call site that then
    creates the wrong store.
    """


class StoreConfigInvalid(ValueError):
    """``store.target`` in a scitex-cards config file is set but unusable.

    Raised, never skipped: a host that WROTE a store into its config and gets
    a different one because the value was malformed is the silent-fallback
    shape this module exists to prevent.
    """


def config_store_target() -> str | None:
    """The DSN ``{~,<project-root>}/.scitex/cards/config.json`` names, or ``None``.

    WHY A FILE, NOT AN ENVIRONMENT VARIABLE (operator ruling, 2026-12-03:
    "everything scitex-cards needs must live in {~,<project-root>}/.scitex/
    cards/"). An environment variable is a rule every launcher has to
    remember, and launchers forget: on scitex-compute-02 every Claude Code
    session started from a shell older than the ``.bashrc`` export ran with no
    ``SCITEX_STORE_DSN``, and ``scitex-cards update`` failed for every
    subagent. A file is a fact the host states once, read by every process
    whatever started it (systemd, cron, ``env -i``, an agent shell).

    Layering is :func:`scitex_cards._config.load_config`'s: the user file
    (``$SCITEX_DIR/cards/config.json``, default ``~/.scitex/cards``) is the
    base, ``<git-root>/.scitex/cards/config.json`` overrides it. A value
    shared with another package belongs in ONE file, symlinked into
    ``.scitex/cards/`` -- never copied.

    The value must be a PostgreSQL DSN WITHOUT a password; libpq reads the
    password from ``~/.pgpass`` (or ``$PGPASSFILE``). A config file is read by
    anything that can read the home directory and is easily shared, so a
    password there is refused rather than used.

    Raises
    ------
    StoreConfigInvalid
        When ``store.target`` is set but is not a PostgreSQL DSN, or embeds a
        password.
    """
    from ._config import store_config_target

    value = store_config_target()
    if value is None:
        return None
    if not is_postgres_url(value):
        raise StoreConfigInvalid(
            f"store.target in the scitex-cards config is not a PostgreSQL DSN "
            f"(got {_describe(value)!r}). Expected the shape "
            "postgresql://host:55432/scitex. Files read: "
            + ", ".join(str(p) for p in _config_paths())
        )
    if _dsn_has_password(value):
        raise StoreConfigInvalid(
            "store.target in the scitex-cards config embeds a password. "
            "Remove it from the DSN and put it in ~/.pgpass (libpq reads it "
            "there). Files read: " + ", ".join(str(p) for p in _config_paths())
        )
    return _with_config_role(value)


def _with_config_role(dsn: str) -> str:
    """Put ``store.role`` into ``dsn`` as its login role when nothing else names one.

    A DSN's user beats ``$PGUSER`` in libpq, so a role written into the DSN
    unconditionally would override every agent's own role. The fallback
    therefore applies ONLY when ``$PGUSER`` is unset and the DSN names no user:
    a bare shell gets the host CLI role, an agent keeps its own.
    """
    from urllib.parse import quote, urlsplit, urlunsplit

    from ._config import store_config_role

    role = store_config_role()
    if role is None or os.environ.get("PGUSER"):
        return dsn
    parts = urlsplit(dsn)
    if parts.username:
        return dsn
    if not _ROLE_RE.fullmatch(role):
        raise StoreConfigInvalid(
            f"store.role in the scitex-cards config is not a PostgreSQL role "
            f"name (got {role!r}). Files read: "
            + ", ".join(str(p) for p in _config_paths())
        )
    netloc = f"{quote(role, safe='')}@{parts.netloc}"
    return urlunsplit(parts._replace(netloc=netloc))


#: A plain role name: what libpq/PostgreSQL accept unquoted, plus '-' and '.'
#: which the fleet's per-agent roles use (e.g. ``ywatanabe__TODO.md``).
_ROLE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]{0,62}")


def _config_paths() -> list[Path]:
    from ._config import config_paths

    return config_paths()


def _describe(value: str) -> str:
    """A config value safe to echo: credentials stripped by the one renderer."""
    from ._store_url import describe_store_target

    return describe_store_target(value)


def _dsn_has_password(dsn: str) -> bool:
    """Whether a URL-form DSN carries a password (userinfo or query)."""
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(dsn)
    if parts.password:
        return True
    return "password" in {k.lower() for k in parse_qs(parts.query)}


def resolve_store_target(explicit: str | Path | None = None) -> str:
    """The store target AS WRITTEN -- a path or a URL, never coerced.

    Precedence, first answer wins:

    1. an explicit function argument;
    2. ``$SCITEX_STORE_DSN`` -- kept ONLY as an explicit override;
    3. ``store.target`` in ``{~,<project-root>}/.scitex/cards/config.json``
       (:func:`config_store_target`) -- where a host states its store;
    4. the scitex-dev shared-store default (per-user local store, refused on
       a host that manages a deployment node).
    """
    if explicit is not None:
        return str(explicit)
    if os.environ.get(ENV_STORE_DSN):
        return _host_store_dsn()
    configured = config_store_target()
    if configured is not None:
        return configured
    return _host_store_dsn()


def _host_store_dsn() -> str:
    # scitex-dev validates SCITEX_STORE_DSN as PostgreSQL and owns the default
    # (scitex-dev#1111: per-user LOCAL store; a host managing a deployment
    # node, ~/.scitex/pg, is refused instead).
    from scitex_dev.store import host_store

    from ._store_plugin import STORE_NAME

    return host_store(pkg=PKG_SHORT, name=STORE_NAME).dsn


def resolve_plugin_target(plugin):
    """WHERE a scitex-dev store plugin lives, as seen from scitex-cards.

    The DM exchange ledger is a scitex-dev plugin and used to resolve through
    ``scitex_dev.store.resolve_target`` directly -- which knows nothing of the
    cards config file. Two resolvers in one process is how cards rows and
    their ledger rows end up in different databases, so the ledger follows
    the SAME chain as every card read: env override, then the cards config,
    then the scitex-dev default.
    """
    from scitex_dev.store import StoreTarget, resolve_target

    if not os.environ.get(ENV_STORE_DSN):
        configured = config_store_target()
        if configured is not None:
            return StoreTarget.postgres(configured, pkg=plugin.pkg, name=plugin.name)
    return resolve_target(plugin)


def database_for(target: str | Path) -> str | Path:
    """Map a resolved store target to a DATABASE, because a label is not one.

    A ``…/tasks.yaml`` target is a DISPLAY LABEL. ``_paths`` builds it as
    ``resolve_db_path(None).parent / "tasks.yaml"`` — good enough to NAME a
    store in a message, never a thing on disk. The YAML tier itself was deleted
    in #512, so nothing reads that file; the name outlived the format.

    HANDING THE LABEL STRAIGHT TO A CONNECTION IS DESTRUCTIVE, not merely
    wrong, and that is why this function exists rather than a comment asking
    callers to be careful. Nothing downstream normalises it —
    :func:`resolve_store_target` returns an explicit argument AS WRITTEN, and so
    do ``resolve_db_path`` and ``connect`` — so a database was CREATED at that
    path, on top of whatever was there.

    MEASURED TWICE, in two subsystems, from the same missing guard:

    * 2026-08-17, the user registry: a registration landed in a PHANTOM STORE
      named ``tasks.yaml`` beside the real board, and ``resolve_user`` degraded
      to the raw name string for every peer.
    * 2026-08-20, the notification inbox: ``inbox_target`` had no guard at all,
      so ``inbox info`` — a verb named *info* — opened the card store as a
      local database and wrote an ``inbox`` table into it. The live artifact:
      ``/home/agent/.scitex/cards/tasks.yaml``, 122880 bytes, a database file
      header, holding 150 rows. A file whose extension says YAML and whose
      contents are a database.

    The second one is the reason this moved OUT of ``_db_users`` and into the
    module that owns store-target resolution. The registry grew a private fix,
    the inbox never got one, and a guard that each subsystem must remember is a
    guard the next subsystem will be missing — the same argument the zero-config
    tier above was abolished on.

    A DSN passes through untouched: a server target is already a database.

    A LABEL NOW RESOLVES TO THE AMBIENT STORE, NOT TO A SIBLING FILENAME. The
    label branch used to answer ``<label>.parent / "cards.db"``, which was the
    right inversion while a store was a file and is a PHANTOM now: that
    filename names no store, so every caller handed it either CREATED one or --
    once the opening door started refusing -- failed outright. Measured on a
    server store: the users-registry read raised ``UnrecognisedStoreTarget``
    naming ``~/.scitex/cards/cards.db``, fail-softed to an empty registry, and
    ``resolve_user`` degraded to the raw name for every peer -- the SAME
    2026-08-17 symptom this function exists to end, reached from the other side.

    So a label is treated as what it is: a NAME for the store, never a location
    of one, and it resolves to whatever the ambient chain resolves to. That
    resolution can RAISE when nothing is configured, and raising is correct --
    the alternative is inventing a target, which is the entire failure class.

    ONLY THE LABEL BRANCH CHANGES. An explicit path argument is still returned
    AS WRITTEN rather than redirected to the ambient store: silently sending an
    explicit target somewhere else is the mirror image of this bug, and the
    opening door already refuses a path loudly and by name.
    """
    text = str(target)
    if is_postgres_url(text):
        return text
    path = Path(text).expanduser()
    if path.suffix in (".yaml", ".yml"):
        return resolve_store_target(None)
    return path


class StoreTargetNotConfigured(RuntimeError):
    """NOBODY configured a store, and this caller refuses to invent one.

    Raised by :func:`require_configured_store_target` for long-running SERVERS,
    which are the callers that must never guess. A one-shot CLI landing on the
    zero-config default is a fresh install behaving correctly; a BOARD landing
    there is a deployment that lost its target and will now serve whatever
    happens to be at that filename, to everyone, indefinitely.

    SINCE 2026-08-13 EVERY CALLER GETS THIS, not just the servers. The sentence
    above described the trade that justified guarding one door at a time; the
    operator retired that trade (the file-backed store abolished fleet-wide)
    after the "fresh
    install behaving correctly" case turned out to be indistinguishable, from
    inside the process, from a cron job whose environment lost the DSN.
    :func:`refuse_zero_config_default` is now where it is raised, and both
    resolvers end there.
    """


def refuse_zero_config_default() -> NoReturn:
    """Refuse, loudly, where the zero-config file default used to answer.

    THE ONE PLACE THIS TEXT LIVES, and the reason it is a function rather than
    two ``raise`` statements: the abolished tier had TWO implementations --
    :func:`resolve_store_target` and ``_db.resolve_db_path``, whose docstrings
    promise to mirror each other's precedence exactly. Two copies of a refusal
    is two things that can drift, and a tier that is closed in one resolver and
    open in the other is the same silent fallback with an extra step.

    THE FILENAME IS STILL COMPUTED, and only for the message. "No store is
    configured" is a diagnosis; naming the file that WOULD have been served is
    what makes it actionable, and it is how a reader recognises the store they
    have been unknowingly reading for a week. Imported lazily for exactly the
    reason the tier always was: a caller with an explicit or env target must
    not hard-require ``scitex_config`` to be importable.

    Raises
    ------
    StoreTargetNotConfigured
        Always. The return annotation is :data:`~typing.NoReturn` so a caller
        that forgets that is a type error rather than a caller that falls
        through and returns ``None`` where a target was promised.
    """
    from scitex_config._ecosystem import local_state

    target = str(local_state.user_path(PKG_SHORT, DEFAULT_DB_FILENAME))
    raise StoreTargetNotConfigured(
        f"REFUSING to serve: no store target is configured, so this would fall "
        f"back to the zero-config default {target!r} -- a filename, not a "
        f"decision. On 2026-08-09 that fallback served a store frozen eight "
        f"days earlier while the fleet wrote elsewhere, and it looked healthy "
        f"the whole time.\n"
        f"Set one of, in precedence order:\n"
        # PORT 55432, NEVER 5432. Operator ruling: 5432 is never scitex and
        # every reference to it is a defect. An example inside a refusal is the
        # worst place to carry one -- it is read by someone who is already lost
        # and looking for exactly this line to copy.
        f"  ${ENV_STORE_DSN}   e.g. postgresql://scitex-primary:55432/scitex_cards\n"
        # The KEY PATH, not the section name. `store` alone sends the reader to
        # write {"store": "<dsn>"}, which _config's fail-soft branch discards in
        # silence -- landing them back here with no idea why.
        f"  the `store.target` key in the scitex-cards config file\n"
        f"Run `scitex-cards resolve-store` to see what this process resolves."
    )


def resolve_store_tier(explicit: str | Path | None = None) -> str:
    """WHICH TIER answers :func:`resolve_store_target` -- the missing signal.

    Returns :data:`TIER_EXPLICIT` for a function argument, :data:`TIER_ENV`
    for ``$SCITEX_STORE_DSN``, :data:`TIER_CONFIG` for the cards config file
    and :data:`TIER_SHARED` for the scitex-dev default.
    """
    if explicit is not None:
        return TIER_EXPLICIT
    if os.environ.get(ENV_STORE_DSN):
        return TIER_ENV
    if config_store_target() is not None:
        return TIER_CONFIG
    return TIER_SHARED


def require_configured_store_target(explicit: str | Path | None = None) -> str:
    """Require a server's store choice before using the shared resolver.

    A nonblank explicit target wins; otherwise a nonblank ``SCITEX_STORE_DSN``
    or ``store.target`` in the cards config is required. An explicitly blank
    target is refused rather than falling through to an ambient choice. The
    scitex-dev default is never a server's store selection.
    """
    selected = (
        str(explicit) if explicit is not None else os.environ.get(ENV_STORE_DSN, "")
    )
    if explicit is None and not selected.strip():
        selected = config_store_target() or ""
    if not selected.strip():
        raise StoreTargetNotConfigured(
            "REFUSING to serve: choose an explicit store target, set "
            "store.target in ~/.scitex/cards/config.json, or set a nonblank "
            f"${ENV_STORE_DSN} before starting the board. "
            "The shared resolver's default is not a server store selection."
        )
    return resolve_store_target(explicit)


def resolve_store_backend(explicit: str | Path | None = None) -> str:
    """Which backend the resolved target names, without opening anything."""
    return backend_of(resolve_store_target(explicit))


def require_db_path(explicit: str | Path | None = None) -> Path:
    """The resolved target as a ``Path``, or a loud refusal if it is a URL.

    For the callers that are genuinely filesystem-only. Use this rather than
    ``resolve_db_path`` wherever handing a URL to path logic would create a
    second store instead of erroring.
    """
    target = resolve_store_target(explicit)
    if is_postgres_url(target):
        raise StoreTargetIsNotAPath(
            f"the store resolves to a {backend_of(target)} URL, not a file; "
            "this caller requires a filesystem path. Use "
            "resolve_store_target() with _backend_connect.connect() instead of "
            "coercing the URL to a Path -- coercion yields a RELATIVE path and "
            "silently creates a different, empty store."
        )
    return Path(target).expanduser()


def store_label(explicit: str | Path | None = None) -> str:
    """The resolved store rendered FOR HUMANS -- safe to print, never a ``Path``.

    Exists because naming the store is not the same operation as opening it, and
    conflating the two broke working verbs. ``scitex-cards list-tasks`` read 301
    rows from PostgreSQL and then raised ``StoreTargetIsNotAPath`` -- not on the
    read, which had already succeeded, but on the header line above it, which
    called ``resolve_db_path`` purely to name where the rows came from. A label
    is a caption; it must not be able to fail the command it captions.

    Two properties this guarantees that ``str(resolve_store_target())`` does not:

    1. NO CREDENTIALS. A DSN may carry a password in its userinfo and secrets in
       its query string, and this string is printed to stdout and into logs. Both
       are stripped. The rest of the DSN is kept verbatim, because "which store
       am I looking at" is the entire question the label exists to answer, and a
       fully-masked label answers it no better than no label at all.
    2. NO ``Path``. ``Path`` collapses ``//`` to ``/``, turning
       ``postgresql://host/db`` into ``postgresql:/host/db`` -- a mangled string
       that has already sent two agents hunting a malformed-URL bug in a config
       that was correct, and that a stale client turned into a real directory
       tree on disk.
    """
    # ONE RENDERING, SHARED. This function did the stripping itself until
    # 2026-09-05, and it was right - but it was the only site that was. The
    # tolerated-read warning built its own label, kept the userinfo, and printed
    # a consumer's password to docker logs. `describe_store_target` is now the
    # single place a target becomes text, and this label is one caller of it.
    from ._store_url import describe_store_target  # noqa: PLC0415

    return describe_store_target(str(resolve_store_target(explicit)))


# EOF
