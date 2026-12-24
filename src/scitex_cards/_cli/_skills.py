#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Browse package-owned skills with shared scitex-dev CLI helpers."""

from __future__ import annotations

import json

import click
import scitex_logging as slogging

from ._compat import deprecated_alias, spec_command_kwargs, spec_group_kwargs

logger = slogging.getLogger(__name__)

_SKILLS_PKG = "scitex-cards"


def _skills_root():
    """Return the skill directory bundled with this owning package."""
    from pathlib import Path

    import scitex_cards

    return Path(scitex_cards.__file__).parent / "_skills" / _SKILLS_PKG


def _legacy_store():
    """Pre-layout store, used only when scitex-dev has no layout installer."""
    from pathlib import Path

    return Path.home() / ".scitex" / "dev" / "skills"


def _layout_installer():
    """scitex-dev's layout installer, or None when scitex-dev predates it."""
    try:
        from scitex_dev.cli import install_package_skills
    except ImportError:
        return None
    return install_package_skills


def _list_skill_files(root):
    """All ``.md`` files under the skills root (recursive), excluding SKILL.md."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*.md") if p.is_file() and p.name != "SKILL.md")


@click.group(
    "skills",
    **spec_group_kwargs(
        summary="List / get / install the bundled agent skills.",
        command_categories=[
            ("Core", ["list", "get", "install", "show-manifest", "propagate"])
        ],
    ),
)
def skills_grp() -> None:
    """Agent-facing skills bundled with scitex-cards (`_skills/scitex-cards/`)."""


@skills_grp.command(
    "list",
    **spec_command_kwargs(
        summary="List bundled skill files.",
        examples=(("{prog} skills list --json", "Machine-readable listing."),),
    ),
)
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def skills_list_cmd(as_json: bool) -> None:
    """List the skill files bundled with this package."""
    root = _skills_root()
    files = _list_skill_files(root)
    if as_json:
        click.echo(json.dumps([{"name": p.stem, "path": str(p)} for p in files]))
        return
    if not files:
        logger.error("no skills found at %s", root)
        raise SystemExit(1)
    for path in files:
        click.echo(f"{path.stem:32s}  {path.relative_to(root)}")


@skills_grp.command(
    "get",
    **spec_command_kwargs(
        summary="Print a skill file by NAME.",
        examples=(("{prog} skills get 02_quick-start", "Print one skill file."),),
    ),
)
@click.argument("name")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def skills_get_cmd(name: str, as_json: bool) -> None:
    """Print the contents of a bundled skill file by NAME (e.g. ``02_quick-start``)."""
    root = _skills_root()
    target_stem = name[:-3] if name.endswith(".md") else name
    match = next((p for p in _list_skill_files(root) if p.stem == target_stem), None)
    if match is None:
        logger.error("skill not found: %s", name)
        available = ", ".join(p.stem for p in _list_skill_files(root)[:8])
        logger.error("available: %s", available)
        raise SystemExit(1)
    if as_json:
        click.echo(
            json.dumps(
                {
                    "name": match.stem,
                    "path": str(match),
                    "content": match.read_text(encoding="utf-8"),
                }
            )
        )
        return
    click.echo(match.read_text(encoding="utf-8"))


@skills_grp.command(
    "install",
    **spec_command_kwargs(
        summary="Install the bundled skills into ~/.scitex/skills/cards/public/.",
        description=(
            "Without --dest, runs scitex-dev's layout install: the skills go "
            "to ~/.scitex/skills/cards/public/ and each skill is linked into "
            "~/.agents/skills/, which Codex reads. ~/.claude/skills/ links to "
            "that, and old links in ~/.codex/skills/ are removed. scitex-dev "
            "before 0.73 links into ~/.claude/skills/ and ~/.codex/skills/. A "
            "scitex-dev without the layout falls back to the deprecated "
            "~/.scitex/dev/skills/ store. "
            "--dest symlinks (--no-link copies) the bundle into DEST; "
            "--claude-symlink then also exposes DEST at ~/.claude/skills/scitex/.",
        ),
        examples=(
            ("{prog} skills install", "Install into the skills layout."),
            ("{prog} skills install --dry-run", "Preview; change nothing."),
            (
                "{prog} skills install --dest /tmp/skills --no-link",
                "Flat copy into /tmp/skills/scitex-cards/.",
            ),
        ),
    ),
)
@click.option(
    "--dest",
    type=click.Path(),
    default=None,
    help="Flat destination dir instead of the default "
    "~/.scitex/skills/cards/public/ layout.",
)
@click.option(
    "--no-link",
    "no_link",
    is_flag=True,
    help="Copy files instead of symlinking (default: symlink).",
)
@click.option(
    "--claude-symlink",
    is_flag=True,
    help="With --dest: also expose DEST at ~/.claude/skills/scitex/.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview the link/copy target; change nothing.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Proceed without confirmation (install is non-interactive).",
)
def skills_install_cmd(
    dest: str | None,
    no_link: bool,
    claude_symlink: bool,
    dry_run: bool,
    yes: bool,
) -> None:
    """Install this package's skills into the skills layout (or --dest)."""
    import os
    import shutil
    from pathlib import Path

    del yes  # accepted for §2 compliance; install never prompts.
    src = _skills_root().resolve()
    if not src.is_dir():
        logger.error("no skills directory at %s", src)
        raise SystemExit(1)

    install_layout = None if dest else _layout_installer()
    if install_layout is not None:
        raise SystemExit(install_layout(_SKILLS_PKG, no_link=no_link, dry_run=dry_run))

    base = Path(dest).expanduser() if dest else _legacy_store()
    target = base / _SKILLS_PKG

    if dry_run:
        action = "copy" if no_link else "symlink"
        click.echo(f"[dry-run] would {action} {src} -> {target}")
        if claude_symlink:
            link = Path.home() / ".claude" / "skills" / "scitex"
            click.echo(f"[dry-run] would symlink {link} -> {base}")
        return

    base.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)

    if no_link:
        shutil.copytree(src, target)
        click.echo(f"copied {src} -> {target}")
    else:
        os.symlink(src, target, target_is_directory=True)
        click.echo(f"linked {target} -> {src}")

    if claude_symlink:
        link = Path.home() / ".claude" / "skills" / "scitex"
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            link.unlink()
        if not link.exists():
            os.symlink(base.resolve(), link, target_is_directory=True)
            click.echo(f"linked {link} -> {base}")
        else:
            click.echo(
                f"warning: {link} exists and is not a symlink — skipping", err=True
            )


def register(group: click.Group) -> None:
    """Attach the ``skills`` group to the root ``group``.

    The ``show-manifest`` + ``propagate`` subcommands live in
    :mod:`scitex_cards._cli._skills_propagate` (kept separate so this module
    stays small + focused on the bundled-skills surface).
    """
    from ._skills_propagate import build_manifest_cmd, build_propagate_cmd

    skills_grp.add_command(build_manifest_cmd())
    deprecated_alias(skills_grp, "manifest", target="show-manifest", remove_in="0.58")
    skills_grp.add_command(build_propagate_cmd())
    group.add_command(skills_grp)


# EOF
