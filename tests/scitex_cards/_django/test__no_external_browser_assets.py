"""Prevent Cards pages from loading browser assets from outside hosts."""

import re
from bisect import bisect
from pathlib import Path

import scitex_cards


def test_cards_pages_do_not_load_external_resources():
    # Arrange
    root = Path(scitex_cards.__file__).resolve().parent / "_django"
    pattern = re.compile(
        r"(?:\bsrc(?:set)?\s*=|<(?:link|image)\b[^>]*\bhref\s*=|"
        r"\b(?:import|fetch|url)\s*\(|\b(?:from|import|@import)\s+)"
        r"\s*[\"'`]?(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}",
        re.IGNORECASE,
    )

    # Act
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

    # Assert
    assert not violations, "\n".join(violations)
