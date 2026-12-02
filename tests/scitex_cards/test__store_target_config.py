#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The store DSN resolves from ``{~,<project-root>}/.scitex/cards/config.json``.

Operator ruling 2026-12-03: everything scitex-cards needs lives under
``.scitex/cards/``; ``$SCITEX_STORE_DSN`` stays only as an explicit override.
REAL files in the real locations ``config_paths()`` reads (``$SCITEX_DIR`` for
the user layer, the git root of the cwd for the project layer), no patching.
Nothing here connects: resolution is inert.
"""

from __future__ import annotations

import json

from scitex_cards import _store_target
from scitex_cards._paths import PKG_SHORT

USER_DSN = "postgresql://user-primary:55432/scitex"
PROJECT_DSN = "postgresql://project-primary:55432/scitex"
ENV_DSN = "postgresql://env-primary:55432/scitex"


def _install(env, tmp_path, *, user=None, project=None, role=None):
    """Write real config files; ``None`` leaves that layer absent. Unsets the env var.

    ``role`` goes into the USER file's ``store.role``.
    """
    env.delete("SCITEX_STORE_DSN")
    user_root = tmp_path / "userscope"
    (user_root / PKG_SHORT).mkdir(parents=True, exist_ok=True)
    env.set("SCITEX_DIR", str(user_root))
    if user is not None:
        store = {"target": user}
        if role is not None:
            store["role"] = role
        (user_root / PKG_SHORT / "config.json").write_text(
            json.dumps({"store": store}), encoding="utf-8"
        )
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    (repo / ".scitex" / PKG_SHORT).mkdir(parents=True, exist_ok=True)
    if project is not None:
        (repo / ".scitex" / PKG_SHORT / "config.json").write_text(
            json.dumps({"store": {"target": project}}), encoding="utf-8"
        )
    env.chdir(repo)


# === the config tier answers when the env var is unset ======================


def test_user_config_names_the_store(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == USER_DSN


def test_user_config_reports_config_tier(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    # Act
    tier = _store_target.resolve_store_tier()
    # Assert
    assert tier == _store_target.TIER_CONFIG


def test_project_config_overrides_user_config(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, project=PROJECT_DSN)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == PROJECT_DSN


def test_project_config_alone_names_the_store(tmp_path, env):
    # Arrange
    _install(env, tmp_path, project=PROJECT_DSN)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == PROJECT_DSN


# === the env var stays an explicit override =================================


def test_env_var_overrides_config(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    env.set("SCITEX_STORE_DSN", ENV_DSN)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == ENV_DSN


def test_env_var_reports_env_tier(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    env.set("SCITEX_STORE_DSN", ENV_DSN)
    # Act
    tier = _store_target.resolve_store_tier()
    # Assert
    assert tier == _store_target.TIER_ENV


def test_explicit_argument_overrides_everything(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    env.set("SCITEX_STORE_DSN", ENV_DSN)
    # Act
    target = _store_target.resolve_store_target("postgresql://explicit:55432/x")
    # Assert
    assert target == "postgresql://explicit:55432/x"


# === refused config values: loud, never skipped =============================


def _refusal(call):
    """The exception ``call`` raises, or ``None`` when it returns."""
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - the test inspects the type
        return exc
    return None


def test_password_in_userinfo_is_refused(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user="postgresql://role:hunter2@primary:55432/scitex")
    # Act
    exc = _refusal(_store_target.resolve_store_target)
    # Assert
    assert isinstance(exc, _store_target.StoreConfigInvalid) and "pgpass" in str(exc)


def test_password_in_query_is_refused(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user="postgresql://primary:55432/scitex?password=x")
    # Act
    exc = _refusal(_store_target.resolve_store_target)
    # Assert
    assert isinstance(exc, _store_target.StoreConfigInvalid)


def test_refusal_does_not_echo_the_password(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user="postgresql://role:hunter2@primary:55432/scitex")
    # Act
    exc = _refusal(_store_target.resolve_store_target)
    # Assert
    assert "hunter2" not in str(exc)


def test_non_postgres_target_is_refused(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=str(tmp_path / "cards.db"))
    # Act
    exc = _refusal(_store_target.resolve_store_target)
    # Assert
    assert isinstance(exc, _store_target.StoreConfigInvalid)


def test_role_without_password_is_accepted(tmp_path, env):
    # Arrange
    dsn = "postgresql://ywatanabe__cli@primary:55432/scitex"
    _install(env, tmp_path, user=dsn)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == dsn


# === servers and the DM ledger follow the same chain ========================


def test_server_requirement_accepts_config(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    # Act
    target = _store_target.require_configured_store_target()
    # Assert
    assert target == USER_DSN


def test_server_requirement_still_refuses_nothing_configured(tmp_path, env):
    # Arrange
    _install(env, tmp_path)
    # Act
    exc = _refusal(_store_target.require_configured_store_target)
    # Assert
    assert isinstance(exc, _store_target.StoreTargetNotConfigured)


def test_dm_ledger_resolves_through_cards_config(tmp_path, env):
    # Arrange
    from scitex_dev.status import LEDGER_TABLE
    from scitex_dev.store import plugin_for

    _install(env, tmp_path, user=USER_DSN)
    # Act
    target = _store_target.resolve_plugin_target(plugin_for(LEDGER_TABLE))
    # Assert
    assert target.dsn == USER_DSN


def test_dm_ledger_keeps_env_override(tmp_path, env):
    # Arrange
    from scitex_dev.status import LEDGER_TABLE
    from scitex_dev.store import plugin_for

    _install(env, tmp_path, user=USER_DSN)
    env.set("SCITEX_STORE_DSN", ENV_DSN)
    # Act
    target = _store_target.resolve_plugin_target(plugin_for(LEDGER_TABLE))
    # Assert
    assert target.dsn == ENV_DSN


# === store.role: the login role for a shell with no $PGUSER =================


def test_role_fills_the_dsn_when_pguser_is_unset(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, role="host__cli")
    env.delete("PGUSER")
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == "postgresql://host__cli@user-primary:55432/scitex"


def test_pguser_beats_the_configured_role(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, role="host__cli")
    env.set("PGUSER", "agent_role")
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == USER_DSN


def test_role_in_the_dsn_beats_the_configured_role(tmp_path, env):
    # Arrange
    dsn = "postgresql://named@user-primary:55432/scitex"
    _install(env, tmp_path, user=dsn, role="host__cli")
    env.delete("PGUSER")
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == dsn


def test_no_role_leaves_the_dsn_unchanged(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN)
    env.delete("PGUSER")
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == USER_DSN


def test_role_with_dots_and_dashes_is_accepted(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, role="ywatanabe__TODO.md")
    env.delete("PGUSER")
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == "postgresql://ywatanabe__TODO.md@user-primary:55432/scitex"


def test_malformed_role_is_refused(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, role="bad role@x")
    env.delete("PGUSER")
    # Act
    exc = _refusal(_store_target.resolve_store_target)
    # Assert
    assert isinstance(exc, _store_target.StoreConfigInvalid)


def test_role_does_not_touch_an_env_override(tmp_path, env):
    # Arrange
    _install(env, tmp_path, user=USER_DSN, role="host__cli")
    env.delete("PGUSER")
    env.set("SCITEX_STORE_DSN", ENV_DSN)
    # Act
    target = _store_target.resolve_store_target()
    # Assert
    assert target == ENV_DSN


def test_dm_ledger_gets_the_configured_role(tmp_path, env):
    # Arrange
    from scitex_dev.status import LEDGER_TABLE
    from scitex_dev.store import plugin_for

    _install(env, tmp_path, user=USER_DSN, role="host__cli")
    env.delete("PGUSER")
    # Act
    target = _store_target.resolve_plugin_target(plugin_for(LEDGER_TABLE))
    # Assert
    assert target.dsn == "postgresql://host__cli@user-primary:55432/scitex"


# EOF
