"""Prevent Cards pages from loading browser assets from outside hosts."""

import re
import subprocess
from bisect import bisect
from os import fsdecode
from pathlib import Path

import scitex_cards


def _tracked_browser_sources(root):
    names = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--", "."]
    )
    return [Path(fsdecode(name)) for name in names.split(b"\0") if name]


def _external_resource_references(root, tracked_sources):
    pattern = re.compile(
        r"(?:\b(?:src(?:set)?|poster|sourceMappingURL)\s*=|"
        r"<(?:link|image)\b[^>]*\bhref\s*=|"
        r"\b(?:import|fetch|url)\s*\(|\b(?:from|import|@import)\s+)"
        r"\s*[\"'`]?(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}",
        re.IGNORECASE,
    )

    violations = []
    built_assets = (root / "static/scitex_cards/assets").rglob("*")
    candidates = set(tracked_sources) | {
        path.relative_to(root) for path in built_assets if path.is_file()
    }
    for path in sorted(candidates):
        if path.suffix not in {".html", ".js", ".css", ".py", ".ts", ".tsx"}:
            continue
        if {"node_modules", "vendor"}.intersection(path.parts):
            continue
        source = (root / path).read_text(encoding="utf-8")
        line_ends = [match.start() for match in re.finditer("\n", source)]
        for match in pattern.finditer(source):
            line_number = bisect(line_ends, match.start()) + 1
            reference = " ".join(match[0].split())
            violations.append(f"{path}:{line_number}: {reference}")
    return violations


def test_cards_pages_do_not_load_external_resources():
    # Arrange
    root = Path(scitex_cards.__file__).resolve().parent / "_django"

    # Act
    violations = _external_resource_references(root, _tracked_browser_sources(root))

    # Assert
    assert not violations, "\n".join(violations)


def test_external_source_map_is_reported(tmp_path):
    # Arrange
    source = tmp_path / "bundle.js"
    source.write_text(
        "//# sourceMappingURL=/static/local.js.map\n"
        "//# sourceMappingURL=https://assets.example.org/remote.js.map\n",
        encoding="utf-8",
    )

    # Act
    violations = _external_resource_references(tmp_path, [Path(source.name)])

    # Assert
    assert violations == ["bundle.js:2: sourceMappingURL=https://assets.example.org"]


def test_external_video_poster_is_reported(tmp_path):
    # Arrange
    source = tmp_path / "page.html"
    source.write_text(
        '<video poster="/static/local.jpg"></video>\n'
        '<video controls\n  poster="//assets.example.org/remote.jpg"></video>\n',
        encoding="utf-8",
    )

    # Act
    violations = _external_resource_references(tmp_path, [Path(source.name)])

    # Assert
    assert violations == ['page.html:3: poster="//assets.example.org']


def test_external_assets_are_reported_in_sources_and_build_output(tmp_path):
    # Arrange
    source = Path("frontend/src/board.ts")
    dependency = Path("frontend/node_modules/react/index.js")
    untracked = Path("frontend/src/scratch.js")
    bundle = Path("static/scitex_cards/assets/index.js")
    for path in (source, dependency, untracked, bundle):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            'fetch("https://assets.example.org/board.js");\n', encoding="utf-8"
        )

    # Act
    violations = _external_resource_references(tmp_path, [source, dependency])

    # Assert
    assert violations == [
        'frontend/src/board.ts:1: fetch("https://assets.example.org',
        'static/scitex_cards/assets/index.js:1: fetch("https://assets.example.org',
    ]
