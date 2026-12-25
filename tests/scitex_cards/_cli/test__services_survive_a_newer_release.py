#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A newer release on PyPI must not end a service at its start.

Measured 2026-12-25: `notifyd` refused with exit 1 because a newer version was
published, systemd restarted it, and it refused again, more than 3,000 times.

The processes here are real and use the real scitex-dev gate. An invented
``scitex_cards-0.0.1.dist-info`` in a temporary ``site-packages`` and an invented
version cache make the install look old. NO STORE IS REACHED: the DSN names port
1 on the loopback, where nothing listens, and every state directory is temporary.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import scitex_cards
from scitex_cards._cli._main import _SERVICE_COMMANDS, main

pytest.importorskip("scitex_dev.staleness")

_SRC = Path(scitex_cards.__file__).resolve().parents[1]
_NO_STORE = "postgresql://nobody@127.0.0.1:1/nothing?connect_timeout=1"
_BEHIND = "scitex-cards 0.0.1 is behind latest 99.0.0"


@pytest.fixture
def stale_env(tmp_path):
    """The environment of a process whose installed version is behind PyPI."""
    site = tmp_path / "site-packages"
    info = site / "scitex_cards-0.0.1.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: scitex-cards\nVersion: 0.0.1\n"
    )
    cache = tmp_path / "version-latest"
    cache.mkdir()
    (cache / "scitex-cards.json").write_text(json.dumps({"latest": "99.0.0"}))
    dropped = ("SCITEX_", "APPTAINER_", "SINGULARITY_", "PYTEST_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    env.update(
        HOME=str(tmp_path),
        PYTHONPATH=os.pathsep.join((str(_SRC), str(site))),
        SCITEX_DIR=str(tmp_path / "state"),
        SCITEX_STORE_DSN=_NO_STORE,
        SCITEX_CARDS_AGENT_ID="test-agent",
        SCITEX_DEV_CONFIG=str(tmp_path / "config.yaml"),
        SCITEX_DEV_KNOB_STATE=str(tmp_path / "knob-state.json"),
        SCITEX_DEV_NO_CURRENCY_REFRESH="1",
        SCITEX_DEV_VERSION_CACHE_DIR=str(cache),
    )
    return env


def _command(*args):
    return [
        sys.executable,
        "-c",
        "from scitex_cards._cli import main; main()",
        *args,
    ]


def _run(env, *args):
    """Run one command to its end, with nothing on its stdin."""
    return subprocess.run(
        _command(*args),
        env=env,
        cwd=env["HOME"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.fixture
def bare_host_env(stale_env):
    """``stale_env``, if the process sees no overlay (there, all only warn)."""
    probe = "from scitex_cards._currency import _running_over_overlay as o; print(o())"
    seen = subprocess.run(
        [sys.executable, "-c", probe],
        env=stale_env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    if seen.stdout.strip() != "False":
        pytest.skip("the temporary directory is on an overlay filesystem")
    return stale_env


@pytest.fixture
def started_notifyd(stale_env):
    """What the real daemon wrote until its first line of output, then SIGTERM."""
    proc = subprocess.Popen(
        _command("notifyd", "--interval", "3600", "--nudge-sweep-minutes", "0"),
        env={**stale_env, "PYTHONUNBUFFERED": "1"},
        cwd=stale_env["HOME"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    first = proc.stdout.readline()
    proc.send_signal(signal.SIGTERM)
    try:
        _, err = proc.communicate(timeout=60)
    finally:
        proc.kill()
    return first, err


def test_notifyd_starts_although_a_newer_version_is_published(started_notifyd):
    # Arrange
    first, _ = started_notifyd
    # Act
    started = first.startswith("# scitex-cards notifyd starting")
    # Assert
    assert started


def test_notifyd_writes_the_warning_once(started_notifyd):
    # Arrange
    _, err = started_notifyd
    # Act
    count = err.count(_BEHIND)
    # Assert
    assert count == 1


@pytest.mark.parametrize(
    "args",
    [
        ("gui", "serve", "--dry-run"),
        ("board", "start", "--dry-run"),
        ("mcp", "start", "--tools-only"),
    ],
    ids=" ".join,
)
def test_a_service_command_goes_on_when_stale(stale_env, args):
    # Arrange
    pytest.importorskip("fastmcp")
    # Act
    done = _run(stale_env, *args)
    # Assert
    assert (done.returncode, done.stderr.count(_BEHIND)) == (0, 1), done.stderr


def test_the_mcp_server_keeps_its_stdout_for_the_protocol(stale_env):
    # Arrange
    pytest.importorskip("fastmcp")
    # Act
    done = _run(stale_env, "mcp", "start", "--tools-only")
    # Assert
    assert done.stdout == ""


def test_a_short_command_still_refuses_when_stale(bare_host_env):
    # Arrange
    args = ("print-shell-completion", "--shell", "bash")
    # Act
    done = _run(bare_host_env, *args)
    # Assert
    assert (done.returncode, _BEHIND in done.stderr) == (1, True)


def test_a_service_refuses_when_the_environment_says_error(bare_host_env):
    # Arrange
    bare_host_env["SCITEX_DEV_CURRENCY_SEVERITY"] = "error"
    # Act
    done = _run(bare_host_env, "gui", "serve", "--dry-run")
    # Assert
    assert done.returncode == 1


@pytest.mark.parametrize(
    "variable, content",
    [
        ("SCITEX_DEV_CONFIG", "currency_severity: error\n"),
        ("SCITEX_DEV_KNOB_STATE", '{"currency_severity": "error"}'),
    ],
    ids=["config", "knob-state"],
)
def test_a_service_refuses_when_a_file_says_error(bare_host_env, variable, content):
    # Arrange
    Path(bare_host_env[variable]).write_text(content)
    # Act
    done = _run(bare_host_env, "gui", "serve", "--dry-run")
    # Assert
    assert done.returncode == 1


def test_a_service_says_nothing_when_the_user_set_silent(stale_env):
    # Arrange
    stale_env["SCITEX_DEV_CURRENCY_SEVERITY"] = "silent"
    # Act
    done = _run(stale_env, "gui", "serve", "--dry-run")
    # Assert
    assert _BEHIND not in done.stderr


def test_every_service_name_is_a_real_command():
    # Arrange
    known = set(main.commands)
    # Act
    unknown = _SERVICE_COMMANDS - known
    # Assert
    assert unknown == set()
