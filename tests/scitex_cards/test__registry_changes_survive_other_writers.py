#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A registry change on one host is not undone by a writer on another.

The heartbeat (every poll) used to write back all users from its own read.
"""

from __future__ import annotations

import os
import subprocess
import sys

from scitex_cards._users import register_user, touch_user
from scitex_cards._users._store_read import load_users

_ALIASES = [f"zoe-{i}" for i in range(25)]

_HOST_B = """
import sys
from scitex_cards._users import add_alias
print("ready", flush=True)
for alias in sys.argv[2:]:
    add_alias(sys.argv[1], alias)
"""


def _names() -> list[str]:
    return sorted(name for user in load_users(None) for name in user.names)


def test_a_heartbeat_keeps_the_aliases_of_another_user(tmp_path):
    # Arrange
    zoe = register_user(kind="agent", names=["zoe"])
    register_user(kind="agent", names=["alice"])
    env = dict(os.environ, SCITEX_DIR=str(tmp_path / "host-b"))
    env["SCITEX_CARDS_TASKS_YAML_SHARED"] = str(tmp_path / "host-b" / "tasks.yaml")
    host_b = subprocess.Popen(
        [sys.executable, "-W", "ignore", "-c", _HOST_B, zoe.id, *_ALIASES],
        env=env, stdout=subprocess.PIPE, text=True,
    )
    host_b.stdout.readline()
    # Act
    while host_b.poll() is None:
        touch_user("alice")
    # Assert
    assert _names() == sorted(["alice", "zoe", *_ALIASES])


# EOF
