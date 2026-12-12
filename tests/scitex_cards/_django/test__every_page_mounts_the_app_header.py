#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Every Cards page serves the shared SDK header as its top row.

The SDK app-header contract (scitex-sdk ``docs/ui/app-header-contract.md``,
checked by ``scitex-sdk app validate`` and the project audit rule
``PS-SDK-APP-HEADER``) requires each app page to mount the shared header
(``data-stx-app-header``) with the project picker, and to render nothing
visible above it. These tests pin that on the RENDERED pages, so the leaf's own
CI catches a regression without needing the SDK checker.

Mocks-free: the real views render the real templates.
"""

from __future__ import annotations

import re

import pytest

pytest.importorskip("django")

from django.test import RequestFactory  # noqa: E402

from scitex_cards._django import views  # noqa: E402
from scitex_cards._django.handlers import project_board as pb  # noqa: E402

_HEADER = re.compile(r"<div\s+data-stx-app-header[\s>]")
#: Visible elements that must not precede the header inside the page body.
_VISIBLE = re.compile(
    r"<(?:h[1-6]|button|select|input(?![^>]*type=\"hidden\")|textarea)\b"
)


class _User:
    is_staff = False
    is_authenticated = True

    def get_username(self) -> str:
        return "alice"


def _request(path: str):
    request = RequestFactory().get(path, HTTP_HOST="127.0.0.1")
    request.user = _User()
    return request


def _state():
    return pb.BoardState(
        state=pb.NO_PROJECT,
        principal="alice",
        is_staff=False,
        project="proj-alpha",
        projects=("proj-alpha",),
    )


_RENDER = {
    "chat": lambda: views.chat_page(_request("/chat")),
    "project_board": lambda: pb.render_project_board(_request("/projects"), _state()),
    "project_card": lambda: pb.render_project_card(
        _request("/projects/card-1"), _state(), "card-1"
    ),
    "standalone": lambda: views.board_page(_request("/legacy")),
}


def _first_visible_in_content(html: str) -> int:
    """First visible control inside the shell's app content pane.

    The SDK shell's own utility panes (AI, files, viewer) render before
    ``#main-content``; they are the host frame, not this page.
    """
    content = html.find('id="main-content"')
    assert content >= 0, "the SDK shell no longer emits #main-content"
    match = _VISIBLE.search(html, content)
    return match.start() if match else len(html)


@pytest.mark.parametrize(
    "name", ["chat", "project_board", "project_card", "standalone"]
)
def test_page_mounts_the_shared_header_before_any_visible_control(name):
    # Arrange
    html = _RENDER[name]().content.decode("utf-8")
    # Act
    header = _HEADER.search(html)
    # Assert
    assert header is not None and header.start() < _first_visible_in_content(html)
