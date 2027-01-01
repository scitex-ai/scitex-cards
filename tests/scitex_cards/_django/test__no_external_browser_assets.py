"""Prevent Cards pages from loading browser assets from outside hosts."""

import re
from bisect import bisect
from pathlib import Path

import scitex_cards


def _external_resource_references(root):
    pattern = re.compile(
        r"(?:\b(?:src(?:set)?|poster|sourceMappingURL)\s*=|"
        r"<(?:link|image)\b[^>]*\bhref\s*=|"
        r"\b(?:import|fetch|url)\s*\(|\b(?:from|import|@import)\s+)"
        r"\s*[\"'`]?(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}",
        re.IGNORECASE,
    )

    violations = []
    for path in sorted(root.rglob("*")):
        if path.suffix not in {".html", ".js", ".css", ".py"}:
            continue
        if "vendor" in path.relative_to(root).parts:
            continue
        source = path.read_text(encoding="utf-8")
        line_ends = [match.start() for match in re.finditer("\n", source)]
        for match in pattern.finditer(source):
            line_number = bisect(line_ends, match.start()) + 1
            reference = " ".join(match[0].split())
            violations.append(f"{path.relative_to(root)}:{line_number}: {reference}")
    return violations


def test_cards_pages_do_not_load_external_resources():
    # Arrange
    root = Path(scitex_cards.__file__).resolve().parent / "_django"

    # Act
    violations = _external_resource_references(root)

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
    violations = _external_resource_references(tmp_path)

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
    violations = _external_resource_references(tmp_path)

    # Assert
    assert violations == ['page.html:3: poster="//assets.example.org']
