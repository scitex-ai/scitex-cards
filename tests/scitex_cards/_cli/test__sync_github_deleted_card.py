#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One deleted card must not stop the import of all later pull requests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from functools import partial

import click
import pytest

from scitex_cards import _store
from scitex_cards._cli._sync_github import _gh_merged_prs

_PULL_REQUESTS = [
    {
        "number": number,
        "title": f"change {number}",
        "repository": {"name": "r9"},
        "author": {"login": "someone"},
    }
    for number in (1, 2)
]


@pytest.fixture
def sync(tmp_path):
    """Run the command with a ``gh`` that lists two merged pull requests."""
    (tmp_path / "prs.json").write_text(json.dumps(_PULL_REQUESTS))
    gh = tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\ncat {tmp_path / 'prs.json'}\n")
    gh.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}")

    def _run() -> int:
        return subprocess.run(
            [sys.executable, "-m", "scitex_cards", "sync-github", "--yes"],
            env=env,
            capture_output=True,
        ).returncode

    return _run


def test_pull_requests_after_a_deleted_card_are_imported(sync):
    # Arrange
    _store.add_task(
        None,
        id="pr-r9-1",
        title="t",
        assignee="lead",
        created_by="lead",
        pr_url="https://github.com/ywatanabe1989/r9/pull/1",
    )
    _store.delete_task(None, "pr-r9-1")
    # Act
    sync()
    # Assert
    assert [t["id"] for t in _store.list_tasks(None)] == ["pr-r9-2"]


def test_github_timeout_is_a_cli_error(tmp_path):
    # Arrange
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nexec sleep 5\n")
    gh.chmod(0o755)

    # Act
    run_search = partial(
        _gh_merged_prs, "2027-01-01", timeout=0.05, gh_executable=str(gh)
    )

    # Assert
    with pytest.raises(click.ClickException, match="gh search prs timed out"):
        run_search()


# EOF
