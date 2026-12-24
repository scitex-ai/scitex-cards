#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for the `scitex-cards skills install` verb.

The existing `test__skills.py` covers `list` and `get`; `install`
was untested. This file fills the gap (lead a2a `1397f103` —
quality work between PR done-record re-sweeps).

Real `tmp_path` destination + `os.symlink` (POSIX-only — Linux
ci-runner is the target). No mocks (STX-NM / PA-306). Each test
points `--dest` at a tmp dir so the install never touches the
operator's real skills store; the default-target tests use a fake HOME.
"""

from __future__ import annotations

import os
import sys
from importlib.metadata import version

import pytest
from click.testing import CliRunner

from scitex_cards._cli import main
from scitex_cards._cli._skills import _SKILLS_PKG, _layout_installer

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="install relies on POSIX symlinks",
)


HAS_LAYOUT = _layout_installer() is not None
HAS_HUB = tuple(map(int, version("scitex-dev").split(".")[:2])) >= (0, 73)


@pytest.fixture
def home(tmp_path):
    """Fake HOME so a default (no --dest) install never touches the real one."""
    home = tmp_path / "home"
    (home / ".claude" / "skills").mkdir(parents=True)
    saved = {key: os.environ.get(key) for key in ("HOME", "SCITEX_DIR")}
    os.environ["HOME"] = str(home)
    os.environ.pop("SCITEX_DIR", None)
    yield home
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


class TestInstallDefault:
    """No --dest: scitex-dev's layout install, or the old store as fallback."""

    @pytest.mark.skipif(not HAS_LAYOUT, reason="scitex-dev predates the layout")
    def test_default_install_writes_layout_public_side(self, home):
        # Arrange
        skill = home / ".scitex/skills/cards/public" / _SKILLS_PKG / "SKILL.md"
        # Act
        result = CliRunner().invoke(main, ["skills", "install", "--no-link"])
        # Assert
        assert (result.exit_code, skill.is_file()) == (0, True)

    @pytest.mark.skipif(not HAS_LAYOUT, reason="scitex-dev predates the layout")
    def test_default_install_links_claude_harness(self, home):
        # Arrange
        link = home / ".claude" / "skills" / _SKILLS_PKG
        # Act
        CliRunner().invoke(main, ["skills", "install", "--no-link"])
        # Assert
        assert link.resolve() == home / ".scitex/skills/cards/public" / _SKILLS_PKG

    @pytest.mark.skipif(not HAS_HUB, reason="scitex-dev before 0.73 has no hub")
    def test_default_install_links_the_agents_hub(self, home):
        # Arrange
        link = home / ".agents" / "skills" / _SKILLS_PKG
        # Act
        CliRunner().invoke(main, ["skills", "install", "--no-link"])
        # Assert
        assert link.resolve() == home / ".scitex/skills/cards/public" / _SKILLS_PKG

    @pytest.mark.skipif(HAS_LAYOUT, reason="fallback only runs on an older scitex-dev")
    def test_default_install_falls_back_to_old_store(self, home):
        # Arrange
        old = home / ".scitex" / "dev" / "skills" / _SKILLS_PKG
        # Act
        result = CliRunner().invoke(main, ["skills", "install"])
        # Assert
        assert (result.exit_code, old.is_symlink()) == (0, True)


class TestInstallDryRun:
    """`--dry-run` previews the planned action without touching disk."""

    def test_dry_run_exits_zero(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        result = runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--dry-run",
            ],
        )
        # Assert
        assert result.exit_code == 0

    def test_dry_run_mentions_symlink_action(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        result = runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--dry-run",
            ],
        )
        # Assert — default mode is symlink.
        assert "symlink" in result.output

    def test_dry_run_with_no_link_mentions_copy(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        result = runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--no-link",
                "--dry-run",
            ],
        )
        # Assert
        assert "copy" in result.output

    def test_dry_run_does_not_create_target(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--dry-run",
            ],
        )
        # Assert — destination dir is unchanged.
        assert not (tmp_path / _SKILLS_PKG).exists()


class TestInstallSymlink:
    """Default mode: symlink the bundled skills root into <dest>/<skills-pkg>."""

    def test_symlink_target_exists_after_install(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        runner.invoke(
            main,
            ["skills", "install", "--dest", str(tmp_path)],
        )
        # Assert
        assert (tmp_path / _SKILLS_PKG).is_symlink()

    def test_symlink_resolves_to_bundled_skills(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        runner.invoke(
            main,
            ["skills", "install", "--dest", str(tmp_path)],
        )
        target = tmp_path / _SKILLS_PKG
        # Assert — the symlink points at the package's own `_skills/<pkg>/`.
        assert target.resolve().name == _SKILLS_PKG

    def test_install_is_idempotent(self, tmp_path):
        # Arrange — install twice. The second run must replace the
        # existing symlink, not error.
        runner = CliRunner()
        runner.invoke(
            main,
            ["skills", "install", "--dest", str(tmp_path)],
        )
        # Act
        result = runner.invoke(
            main,
            ["skills", "install", "--dest", str(tmp_path)],
        )
        # Assert
        assert result.exit_code == 0


class TestInstallNoLink:
    """`--no-link` copies the tree instead of symlinking."""

    def test_no_link_target_is_real_dir(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--no-link",
            ],
        )
        target = tmp_path / _SKILLS_PKG
        # Assert
        assert target.is_dir() and not target.is_symlink()

    def test_no_link_contains_quick_start(self, tmp_path):
        # Arrange
        runner = CliRunner()
        # Act
        runner.invoke(
            main,
            [
                "skills",
                "install",
                "--dest",
                str(tmp_path),
                "--no-link",
            ],
        )
        # Assert — the copied tree carries the canonical 02_quick-start.md.
        assert any(
            p.name == "02_quick-start.md"
            for p in (tmp_path / _SKILLS_PKG).rglob("*.md")
        )


def test_the_bundled_skills_directory_is_named_for_this_package():
    """The ONE place the skills directory name is spelled out.

    Every other assertion derives it from ``_SKILLS_PKG``, so the name lives in
    exactly one test instead of a dozen string literals. When it moved from
    ``scitex-cards`` to ``scitex-cards`` (2026-07-20, operator directive: stop
    using the card paths), the hardcoded copies all failed at once and said
    nothing about which was the contract and which was an echo of it.

    Pinned because it IS a contract — other packages resolve this path on disk.
    """
    # Arrange
    # Act
    name = _SKILLS_PKG
    # Assert
    assert name == "scitex-cards"


def test_the_bundled_skills_directory_exists_on_disk():
    """The NAME being right and the DIRECTORY being there are separate claims.

    Split under STX-TQ007: a rename that updated the constant but not the
    packaged data satisfies the name assertion and fails this one, which is
    precisely the failure other packages would hit when they resolve the path.
    """
    # Arrange
    from scitex_cards._cli._skills import _skills_root

    # Act
    root = _skills_root()
    # Assert
    assert root.is_dir(), f"bundled skills missing at {root}"
