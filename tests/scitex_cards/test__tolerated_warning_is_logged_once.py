#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A process logs the read-side TOLERATED line once per card, not on every load.

A real process per case: the memory is per process, and so is the default
filter of ``warnings`` that decides what reaches stderr.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

_LOADS = """
import sys
from scitex_cards._validate import WRITE_SOURCE, _validate_tasks
source = WRITE_SOURCE if sys.argv[1] == "write" else "a-store"
for status in sys.argv[2:]:
    _validate_tasks([{"id": "t1", "title": "a card", "status": status}], source)
"""


def _logged(side, *statuses):
    """How many TOLERATED log lines a process writes while it loads each status."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", _LOADS, side, *statuses],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return done.stderr.count("TOLERATED")


@pytest.mark.parametrize(
    ("side", "statuses", "expected"),
    [
        ("read", ("odd", "odd", "odd"), 1),
        ("read", ("odd", "other", "odd"), 2),
        ("write", ("odd", "odd"), 2),
    ],
    ids=["same-value", "changed-value", "write-side-every-time"],
)
def test_the_log_line_is_written_once_per_value(side, statuses, expected):
    # Arrange
    loads = statuses
    # Act
    count = _logged(side, *loads)
    # Assert
    assert count == expected
