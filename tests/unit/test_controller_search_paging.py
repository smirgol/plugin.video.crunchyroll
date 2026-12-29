"""
Unit tests for the "next page" entry of controller.search_anime. The offset is a number of entries.

ctx.args is the shared module-level mock from conftest, so every attribute change goes through monkeypatch.
The round trip test uses the real Args, built from the URL of the next page entry, like Kodi does.
"""

from unittest.mock import MagicMock

import pytest

import resources.lib.controller as controller
from resources.lib import presentation
from resources.lib.context import PluginContext
from resources.lib.models.args import Args

UNWATCHED_FIRST_BIT = 32
ADDON_URL = "plugin://plugin.video.crunchyroll"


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


@pytest.fixture
def open_search_url(ctx, monkeypatch):
    """Open a search URL with the real Args and next page entry.

    Returns the args, the input dialog, the query parameters sent and the URL of the next page entry.
    """

    def _open(url, typed=None):
        args = Args.from_argv([url, "1", ""])
        monkeypatch.setattr(args.addon, "getSetting", lambda name: "false")
        gui, plugin = MagicMock(), MagicMock()
        gui.Dialog.return_value.input.return_value = typed
        monkeypatch.setattr(controller, "xbmcgui", gui)
        monkeypatch.setattr(controller.view, "xbmcplugin", plugin)
        monkeypatch.setattr(controller.view, "add_listables", MagicMock())
        monkeypatch.setattr(controller, "get_listables_from_response", MagicMock(return_value=[]))
        entries = [{"id": str(index)} for index in range(50)]
        ctx.api.make_request.return_value = {"items": [{"items": entries, "total": 500}]}

        assert controller.search_anime(PluginContext(api=ctx.api, args=args, monitor=ctx.monitor)) is True

        plugin.addDirectoryItem.assert_called_once()
        return (
            args,
            gui.Dialog.return_value.input,
            ctx.api.make_request.call_args.kwargs["params"],
            plugin.addDirectoryItem.call_args.kwargs["url"],
        )

    return _open


def _next_page_segments(term, offset):
    return ["", "menu", "search", "search", presentation.quote_value(term), "offset", str(offset)]


@pytest.mark.parametrize(
    "term",
    [
        "frieren",
        "one piece",
        "Fate/Zero",
        "C++",
        "100%",
        "Re:Zero & more?",
        "Übel Blatt",
        "進撃の巨人",
        "offset",
        "{offset}",
    ],
    ids=[
        "word",
        "space",
        "slash",
        "plus",
        "percent",
        "reserved",
        "umlaut",
        "japanese",
        "route_keyword",
        "placeholder",
    ],
)
def test_next_pages_keep_the_search_term(open_search_url, term):
    _, first_input, first_params, second_url = open_search_url(f"{ADDON_URL}/menu/search", typed=term)

    first_input.assert_called_once()
    assert (first_params["q"], first_params["start"]) == (term, 0)
    assert second_url.startswith(ADDON_URL)
    assert second_url[len(ADDON_URL) :].split("/") == _next_page_segments(term, 50)

    args, second_input, second_params, third_url = open_search_url(second_url)

    assert args.get_arg("mode") == "search"
    assert args.get_arg("search") == term
    assert args.get_arg("offset", 0, int) == 50
    second_input.assert_not_called()
    assert (second_params["q"], second_params["start"]) == (term, 50)
    assert third_url[len(ADDON_URL) :].split("/") == _next_page_segments(term, 100)

    args, third_input, third_params, _ = open_search_url(third_url)

    assert args.get_arg("search") == term
    third_input.assert_not_called()
    assert (third_params["q"], third_params["start"]) == (term, 100)
