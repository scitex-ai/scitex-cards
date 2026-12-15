#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The project-scoped pages render the SHARED header, naming the same product.

Operator 2026-10-23: the in-app header must read "SciTeX Cards" (board_v3
and DM were fixed in 8d62a509). The project-scoped siblings —
``project_board.html`` / ``project_card.html`` — used to carry their own
``<h1 data-stx-leaf-title>`` band. The SDK app-header contract
(``scitex-sdk app validate``, PS-SDK-APP-HEADER) requires every app page to
mount the shared header with its project picker as the top row, so these
pages now include ``_page_header.html`` like the board and DM pages, and the
product name comes from that one include.

Mocks-free: read the source files.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("django")

from scitex_cards._django import views  # noqa: E402

_TEMPLATES = Path(views.__file__).resolve().parent / "templates" / "scitex_cards"
_INCLUDE = re.compile(
    r'\{%\s*include\s+"scitex_cards/_page_header\.html"\s+with\s+'
    r'page_title="([^"]*)"'
)


@pytest.mark.parametrize("template", ["project_board.html", "project_card.html"])
def test_project_scoped_page_names_the_product_through_the_shared_header(
    template: str,
) -> None:
    """The page includes the shared header, titled "SciTeX Cards"."""
    # Arrange
    source = (_TEMPLATES / template).read_text(encoding="utf-8")
    # Act
    titles = _INCLUDE.findall(source)
    # Assert
    assert titles == ["SciTeX Cards"]


@pytest.mark.parametrize("template", ["project_board.html", "project_card.html"])
def test_project_scoped_page_renders_no_second_title(template: str) -> None:
    """No hand-rolled title or version beside the shared header."""
    # Arrange
    source = (_TEMPLATES / template).read_text(encoding="utf-8")
    # Act
    forked = ("data-stx-leaf-title" in source, "data-stx-leaf-version" in source)
    # Assert
    assert forked == (False, False)
