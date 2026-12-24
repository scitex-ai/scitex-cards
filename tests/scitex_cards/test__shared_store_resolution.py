"""Cards shared state has one primitive-owned PostgreSQL identity."""

from __future__ import annotations

import pytest

from scitex_cards._inbox_postgres import resolve_dsn
from scitex_cards._store import resolve_store
from scitex_cards._store_target import resolve_store_target


_SHARED = "postgresql://cards@127.0.0.1:55432/scitex"
_OTHER = "postgresql://cards@127.0.0.1:59999/wrong"
_RETIRED_STORE = "SCITEX_CARDS_" + "DB"
_RETIRED_INBOX = "SCITEX_CARDS_" + "INBOX_DSN"


@pytest.fixture
def shared_store(env) -> str:
    env.set("SCITEX_STORE_DSN", _SHARED)
    env.set(_RETIRED_STORE, _OTHER)
    env.set(_RETIRED_INBOX, _OTHER)
    env.set("SCITEX_CARDS_NOTIFY_DSN", _OTHER)
    return _SHARED


def test_ambient_card_and_inbox_state_use_the_primitive(shared_store: str) -> None:
    # Arrange
    expected = (shared_store, shared_store)
    # Act
    observed = (resolve_store_target(), resolve_dsn())
    # Assert
    assert observed == expected


def test_explicit_store_still_wins(shared_store: str) -> None:
    # Arrange
    expected = (_OTHER, _OTHER)
    # Act
    observed = (resolve_store_target(_OTHER), resolve_dsn(_OTHER))
    # Assert
    assert observed == expected


def test_primitive_rejects_a_filesystem_store(env) -> None:
    # Arrange
    env.set("SCITEX_STORE_DSN", "/tmp/cards.db")
    # Act
    # Assert
    with pytest.raises(Exception, match="not a Postgres DSN"):
        resolve_store_target()


def test_cards_specific_store_variables_are_not_consulted(
    env, tmp_path,
) -> None:
    # Arrange: no override, isolated HOME/SCITEX_DIR -> scitex-dev's zero-config
    # default, which since 0.66.x (scitex-dev#1111) is the per-user LOCAL socket
    # store, never a fleet host. Retired Cards variables must not redirect it.
    home = tmp_path / "home"
    home.mkdir()
    env.set("HOME", str(home))
    env.set("SCITEX_DIR", str(tmp_path / "sx"))
    env.delete("SCITEX_STORE_DSN")
    env.set(_RETIRED_STORE, _OTHER)
    env.set(_RETIRED_INBOX, _OTHER)
    # Act
    resolved = resolve_store_target()
    observed = (resolved != _OTHER, "host=/" in resolved, ":55432/" in resolved, resolve_dsn())
    # Assert
    assert observed == (True, True, False, resolved)


def test_resolution_report_uses_the_shared_check_contract(shared_store: str) -> None:
    # Arrange
    expected = {
        "name": "cards_store_resolution",
        "ok": True,
        "detail": (
            "Cards shared state resolves through scitex-dev to "
            "'postgresql://cards@127.0.0.1:55432/scitex'."
        ),
        "hint": None,
    }
    # Act
    observed = resolve_store()["store_resolution"]
    # Assert
    assert observed == expected
