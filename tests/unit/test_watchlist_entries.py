"""
Unit tests for loading the complete watchlist.

The loaded list is the content of the backup. An incomplete or unclear answer must therefore be an error and never
a shorter list.
"""

import copy
import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from resources.lib.api import API
from resources.lib.context import PluginContext
from resources.lib.models.account import AccountData
from resources.lib.models.exceptions import CrunchyrollError, LoginError

ACCOUNT_ID = "acc-1"
LIST_URL = f"https://beta-api.crunchyroll.com/content/v1/{ACCOUNT_ID}/watchlist"
MAX_REQUESTS = 20
MISSING = object()


# The module is imported inside the helpers, so that a missing module fails the single tests and not the collection.
def _load(ctx):
    from resources.lib.watchlist.entries import load_watchlist

    return load_watchlist(ctx)


def _entry(content_id, title):
    from resources.lib.watchlist.entries import WatchlistEntry

    return WatchlistEntry(content_id=content_id, title=title)


def _assert_incomplete(ctx):
    from resources.lib.watchlist.entries import IncompleteWatchlistError

    with pytest.raises(IncompleteWatchlistError):
        _load(ctx)


def _series(content_id, title="A series"):
    return {"panel": {"id": content_id, "type": "series", "title": title}}


def _series_items(count):
    return [_series(f"GR{number}", f"Series {number}") for number in range(count)]


def _episode(content_id="GEPISODE1", href=None, **metadata):
    panel = {"id": content_id, "type": "episode", "title": "Episode title", "episode_metadata": metadata}
    if href is not None:
        panel["__links__"] = {"episode/series": {"href": href}}
    return {"panel": panel}


def _fixture_episode():
    """Watchlist item of the series Saga of Tanya the Evil."""
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json", encoding="utf-8") as f:
        return copy.deepcopy(json.load(f)["watchlist_episode_item"])


def _page(items, total):
    return {"items": items, "total": total}


class FakeRequests:
    """Stands in for API.make_request: gives the prepared answers in order, exceptions are raised."""

    def __init__(self, answer):
        self._answer = answer
        self.params = []

    def __call__(self, method, url, headers=None, params=None, data=None, json_data=None, is_retry=False):
        assert (method, url) == ("GET", LIST_URL)
        if len(self.params) >= MAX_REQUESTS:
            pytest.fail("loading the watchlist does not come to an end")
        self.params.append(dict(params or {}))
        answer = self._answer(len(self.params) - 1, self.params[-1])
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def ctx():
    api = API()
    api.account_data = AccountData({"account_id": ACCOUNT_ID})
    return PluginContext(api=api, args=SimpleNamespace(subtitle="de-DE"), monitor=MagicMock())


@pytest.fixture
def answer_with(ctx, monkeypatch):
    """Prepare one answer per request. Further requests get an empty page with the total of the last answer."""

    def _answer_with(*answers):
        def answer(number, params):
            if number < len(answers):
                return answers[number]
            last = answers[-1]
            return _page([], last.get("total") if isinstance(last, dict) else 0)

        fake = FakeRequests(answer)
        monkeypatch.setattr(ctx.api, "make_request", fake)
        return fake

    return _answer_with


@pytest.fixture
def serve(ctx, monkeypatch):
    """Serve a list like the API does, with at most page_size items per answer."""

    def _serve(items, page_size):
        def answer(number, params):
            start = params.get("start", 0)
            return _page(items[start : start + min(params["n"], page_size)], len(items))

        fake = FakeRequests(answer)
        monkeypatch.setattr(ctx.api, "make_request", fake)
        return fake

    return _serve


class TestPaging:
    def test_single_page_in_delivered_order(self, ctx, answer_with):
        requests = answer_with(_page([_series("GRZ", "Zebra"), _series("GRA", "Ape"), _series("GRM", "Mole")], 3))

        assert _load(ctx) == [_entry("GRZ", "Zebra"), _entry("GRA", "Ape"), _entry("GRM", "Mole")]
        assert requests.params == [{"n": 1024, "locale": "de-DE", "start": 0}]

    @pytest.mark.parametrize(
        ("count", "page_size", "starts"),
        [(5, 2, [0, 2, 4]), (4, 2, [0, 2]), (1025, 1024, [0, 1024])],
    )
    def test_all_pages_are_loaded(self, ctx, serve, count, page_size, starts):
        requests = serve(_series_items(count), page_size)

        entries = _load(ctx)

        assert [entry.content_id for entry in entries] == [f"GR{number}" for number in range(count)]
        assert requests.params == [{"n": 1024, "locale": "de-DE", "start": start} for start in starts]

    def test_empty_watchlist(self, ctx, answer_with):
        answer_with(_page([], 0))

        assert _load(ctx) == []


# Each answer would complete the list if its flaw was ignored: it holds the one item that is still missing.
UNUSABLE_ANSWERS = [
    pytest.param(lambda total: None, id="no-answer"),
    pytest.param(lambda total: {}, id="empty-answer"),
    pytest.param(lambda total: {"error": "content.some_error"}, id="error"),
    pytest.param(lambda total: {"error": "x", **_page([_series("GRLAST")], total)}, id="error-with-items"),
    pytest.param(lambda total: {"items": [_series("GRLAST")]}, id="no-total"),
    pytest.param(lambda total: _page([_series("GRLAST")], None), id="total-none"),
    pytest.param(lambda total: _page([_series("GRLAST")], str(total)), id="total-text"),
    pytest.param(lambda total: {"total": total}, id="no-items"),
    pytest.param(lambda total: _page(None, total), id="items-none"),
    pytest.param(lambda total: _page({"0": _series("GRLAST")}, total), id="items-not-a-list"),
    pytest.param(lambda total: {"data": [_series("GRLAST")], "total": total}, id="items-under-other-key"),
    pytest.param(lambda total: _page([], total), id="empty-page-before-total"),
]


class TestIncompleteAnswers:
    @pytest.mark.parametrize("make_answer", UNUSABLE_ANSWERS)
    def test_unusable_first_page(self, ctx, answer_with, make_answer):
        answer_with(make_answer(1))

        _assert_incomplete(ctx)

    @pytest.mark.parametrize("make_answer", UNUSABLE_ANSWERS)
    def test_unusable_later_page_never_gives_a_partial_list(self, ctx, answer_with, make_answer):
        answer_with(_page(_series_items(2), 3), make_answer(3))

        _assert_incomplete(ctx)

    @pytest.mark.parametrize(
        "answers",
        [
            pytest.param([_page(_series_items(2), 1)], id="first-page"),
            pytest.param([_page(_series_items(1), 0)], id="total-zero"),
            pytest.param([_page(_series_items(2), 3), _page([_series("GRX"), _series("GRY")], 3)], id="later-page"),
        ],
    )
    def test_more_items_than_total(self, ctx, answer_with, answers):
        answer_with(*answers)

        _assert_incomplete(ctx)

    @pytest.mark.parametrize(
        "answers",
        [
            pytest.param([_page([_series("GR1"), _series("GR2"), _series("GR1")], 3)], id="same-page"),
            pytest.param([_page([_series("GR1"), _series("GR2")], 3), _page([_series("GR2")], 3)], id="later-page"),
            pytest.param(
                [_page([_episode("GE1", series_id="GR1"), _episode("GE2", series_id="GR1")], 2)],
                id="two-episodes-of-one-series",
            ),
        ],
    )
    def test_content_id_appears_twice(self, ctx, answer_with, answers):
        answer_with(*answers)

        _assert_incomplete(ctx)

    def test_list_that_shrinks_while_loading_is_not_taken_as_complete(self, ctx, answer_with):
        """GR0 was removed elsewhere after the first page. GR2 moves up and is on neither of the two pages."""
        answer_with(_page([_series("GR0"), _series("GR1")], 4), _page([_series("GR3")], 3))

        _assert_incomplete(ctx)

    def test_list_that_grows_while_loading_is_not_taken_as_complete(self, ctx, answer_with):
        """An entry was added elsewhere after the first page. The first total would already be reached."""
        answer_with(_page([_series("GR0"), _series("GR1")], 3), _page([_series("GR2")], 4))

        _assert_incomplete(ctx)

    @pytest.mark.parametrize("error", [CrunchyrollError("[500] broken"), LoginError("Request timeout")], ids=repr)
    @pytest.mark.parametrize("previous", [[], [_page(_series_items(2), 3)]], ids=["first-page", "later-page"])
    def test_api_exceptions_pass_through(self, ctx, answer_with, previous, error):
        answer_with(*previous, error)

        with pytest.raises(type(error)) as raised:
            _load(ctx)

        assert raised.value is error


class TestEntryWithoutUsableId:
    @pytest.mark.parametrize(
        "item",
        [
            pytest.param(None, id="item-none"),
            pytest.param("GR9P57W96", id="item-text"),
            pytest.param({}, id="no-panel"),
            pytest.param({"panel": None}, id="panel-none"),
            pytest.param({"panel": "GR9P57W96"}, id="panel-text"),
            pytest.param({"panel": {}}, id="panel-empty"),
            pytest.param({"panel": {"type": "series", "title": "No id"}}, id="series-without-id"),
            pytest.param(_series(None), id="id-none"),
            pytest.param(_series(""), id="id-empty"),
            pytest.param(_series(" "), id="id-blank"),
            pytest.param(_series("gr9p57w96"), id="id-lower-case"),
            pytest.param(_series("GR9P57W96/"), id="id-with-slash"),
            pytest.param(_series("GR9P57W96\n"), id="id-with-newline"),
            pytest.param(_series(123), id="id-number"),
            pytest.param(_episode(), id="episode-without-series"),
            pytest.param({"panel": {"id": "GEPISODE1", "type": "episode"}}, id="episode-without-metadata"),
            pytest.param(_episode(series_id="not an id"), id="episode-with-invalid-series"),
            pytest.param(_episode(href=""), id="episode-with-empty-link"),
            pytest.param(_episode(href="/cms/v2/DE/M3/crunchyroll/series/"), id="episode-link-without-id"),
            pytest.param(
                {"panel": {"id": "GM1", "type": "movie", "movie_metadata": {"movie_listing_id": "not an id"}}},
                id="movie-with-invalid-listing",
            ),
        ],
    )
    def test_refuses_the_whole_list(self, ctx, answer_with, item):
        answer_with(_page([_series("GRFIRST"), item, _series("GRLAST")], 3))

        _assert_incomplete(ctx)


def _fixture_episode_with(**metadata):
    item = _fixture_episode()
    for key, value in metadata.items():
        if value is MISSING:
            del item["panel"]["episode_metadata"][key]
        else:
            item["panel"]["episode_metadata"][key] = value
    return item


def _movie(movie_metadata=MISSING):
    panel = {"id": "GMOVIE1", "type": "movie", "title": "Panel title"}
    if movie_metadata is not MISSING:
        panel["movie_metadata"] = movie_metadata
    return {"panel": panel}


class TestIdAndTitle:
    @pytest.mark.parametrize(
        ("item", "content_id", "title"),
        [
            pytest.param(_fixture_episode(), "GR9P57W96", "Saga of Tanya the Evil", id="episode"),
            pytest.param(
                _fixture_episode_with(series_id=MISSING),
                "GR9P57W96",
                "Saga of Tanya the Evil",
                id="episode-series-from-link",
            ),
            pytest.param(
                _fixture_episode_with(series_id=None),
                "GR9P57W96",
                "Saga of Tanya the Evil",
                id="episode-series-none-from-link",
            ),
            pytest.param(_episode(series_id="GR1"), "GR1", "Episode title", id="episode-without-series-title"),
            pytest.param(
                _episode(series_id="GR1", series_title=None),
                "GR1",
                "Episode title",
                id="episode-series-title-none",
            ),
            pytest.param(_series("GRVN8VK8R", "Frieren"), "GRVN8VK8R", "Frieren", id="series"),
            pytest.param(
                {"panel": {"id": "GLISTING1", "type": "movie_listing", "title": "A movie"}},
                "GLISTING1",
                "A movie",
                id="movie-listing",
            ),
            pytest.param(
                _movie({"movie_listing_id": "GLISTING1", "movie_listing_title": "A movie"}),
                "GLISTING1",
                "A movie",
                id="movie",
            ),
            pytest.param(_movie(), "GMOVIE1", "Panel title", id="movie-without-metadata"),
            pytest.param(_movie({}), "GMOVIE1", "Panel title", id="movie-without-listing"),
        ],
    )
    def test_id_and_title_by_type(self, ctx, answer_with, item, content_id, title):
        answer_with(_page([item], 1))

        assert _load(ctx) == [_entry(content_id, title)]

    @pytest.mark.parametrize(
        "item",
        [
            pytest.param({"panel": {"id": "GR1", "type": "series"}}, id="missing"),
            pytest.param(_series("GR1", None), id="none"),
            pytest.param(_series("GR1", ""), id="empty"),
            pytest.param(
                {"panel": {"id": "GE1", "type": "episode", "episode_metadata": {"series_id": "GR1"}}},
                id="episode-without-any-title",
            ),
        ],
    )
    def test_id_replaces_a_missing_title(self, ctx, answer_with, item):
        answer_with(_page([item], 1))

        assert _load(ctx) == [_entry("GR1", "GR1")]


def test_entry_cannot_be_changed():
    entry = _entry("GR1", "A series")

    with pytest.raises(FrozenInstanceError):
        entry.content_id = "GR2"
