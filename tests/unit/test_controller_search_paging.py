"""
Unit tests for the "next page" entry of controller.search_anime. The offset is a number of entries.

ctx.args is the shared module-level mock from conftest, so every attribute change goes through monkeypatch.
"""

from unittest.mock import MagicMock

import pytest

import resources.lib.controller as controller

UNWATCHED_FIRST_BIT = 32


@pytest.fixture
def search(ctx, monkeypatch):
    """Run a search for one response page; returns the mocks of the view output."""

    def _search(offset, total, received):
        args = {"search": "frieren", "offset": offset, "mode": "search"}
        monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
        monkeypatch.setattr(ctx.args, "get_arg", lambda key, default=None, *a, **kw: args.get(key, default))
        monkeypatch.setattr(controller, "get_listables_from_response", MagicMock(return_value=[]))
        monkeypatch.setattr(controller, "add_next_page_item", MagicMock())
        for name in ("add_listables", "end_of_directory"):
            monkeypatch.setattr(controller.view, name, MagicMock())
        entries = [{"id": str(index)} for index in range(received)]
        ctx.api.make_request.return_value = {"items": [{"items": entries, "total": total}]}

        assert controller.search_anime(ctx) is True
        assert ctx.api.make_request.call_args.kwargs["params"]["start"] == offset
        return controller.add_next_page_item

    return _search


@pytest.mark.parametrize(
    ("offset", "total", "received"),
    [(0, 120, 50), (50, 101, 50), (100, 160, 50), (100, 151, 50)],
    ids=["first_page", "page_2_one_left", "page_3_entries_left", "page_3_one_left"],
)
def test_next_page_while_entries_are_left(ctx, search, offset, total, received):
    next_page = search(offset, total, received)

    next_page.assert_called_once_with(ctx, offset=offset + 50, mode="search", search="frieren")


@pytest.mark.parametrize(
    ("offset", "total", "received"),
    [(0, 50, 50), (100, 150, 50), (100, 120, 20)],
    ids=["first_page_exactly_full", "last_page_exactly_full", "last_page_partial"],
)
def test_no_next_page_after_last_entry(search, offset, total, received):
    next_page = search(offset, total, received)

    next_page.assert_not_called()


def test_search_does_not_ask_for_unwatched_first(search):
    search(0, 1, 1)

    assert controller.view.add_listables.call_args.kwargs["options"] & UNWATCHED_FIRST_BIT == 0
