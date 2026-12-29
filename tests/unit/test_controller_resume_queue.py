"""
Unit tests for the version switch of top-level entries in controller.show_resume_episodes and show_queue.

Resume and queue entries play the wanted version picked from the episode's versions (Schritt 3d, Issue #136);
the history shows what was actually watched and never switches.

Also covered: the queue asks view.add_listables to list unwatched entries first, resume asks it to hide watched
entries, and resume is split into pages. Only the queue offers to remove an entry.
ctx.args is the shared module-level mock
from conftest, so every attribute change goes through monkeypatch.
"""

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import resources.lib.controller as controller
from resources.lib.context import PluginContext
from resources.lib.models.args import Args
from resources.lib.models.content import EpisodeData

DUB_SETTINGS = {
    "filter_dubs_by_language": "true",
    "show_dubs_by_language": "true",
    "show_dubs_by_language_fallback": "true",
}
SUBS_AND_DUBS_SETTINGS = {
    "filter_dubs_by_language": "true",
    "show_dubs_by_language": "true",
    "show_subs_by_language": "true",
}
FILTER_OFF_SETTINGS = {"filter_dubs_by_language": "false"}

PLAYHEAD = 321

OWN = {
    "id": "GE00380136JAJP",
    "episode_id": "GE00380136JAJP",
    "stream_id": "GE00380136JAJPV",
    "audio_locale": "ja-JP",
    "season_id": "GS00380130JAJP",
}
GERMAN = {
    "id": "GE00380136DEDE",
    "episode_id": "GE00380136DEDE",
    "stream_id": "GE00380136DEDEV",
    "audio_locale": "de-DE",
    "season_id": "GS00380130DEDE",
}


def _watchlist_episode_item():
    """Watchlist item of Saga of Tanya the Evil in ja-JP, carrying a de-DE version."""
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        item = copy.deepcopy(json.load(f)["watchlist_episode_item"])
    item["playhead"] = PLAYHEAD
    return item


def _response(key):
    return {key: [_watchlist_episode_item()], "total": 1}


@pytest.fixture
def view_mock(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(controller, "view", mock)
    return mock


@pytest.fixture
def render_error_mock(monkeypatch):
    mock = MagicMock(return_value=False)
    monkeypatch.setattr(controller, "render_error_directory", mock)
    return mock


@pytest.fixture
def configure(ctx, monkeypatch, view_mock, render_error_mock):
    def _configure(settings, response):
        monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
        monkeypatch.setattr(ctx.args, "subtitle_fallback", "en-US")
        monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: settings.get(name, "false"))
        monkeypatch.setattr(ctx.args, "get_arg", lambda key, default=None, *args, **kwargs: default)
        ctx.api.make_request.return_value = response

    return _configure


def _episode(view_mock):
    view_mock.add_listables.assert_called_once()
    listables = view_mock.add_listables.call_args.kwargs["listables"]
    assert len(listables) == 1
    assert isinstance(listables[0], EpisodeData)
    return listables[0]


def _identity(episode):
    """The ids playback and the context menu use; episode_id/stream_id/season_id as get_info() hands them on."""
    info = episode.get_info()
    return {
        "id": episode.id,
        "episode_id": info["episode_id"],
        "stream_id": info["stream_id"],
        "audio_locale": episode.audio_locale,
        "season_id": info["season_id"],
    }


SWITCHING_VIEWS = [
    pytest.param(controller.show_resume_episodes, "data", id="resume"),
    pytest.param(controller.show_queue, "items", id="queue"),
]


@pytest.mark.parametrize(("show", "key"), SWITCHING_VIEWS)
def test_dub_settings_switch_entry_to_wanted_version(ctx, configure, view_mock, render_error_mock, show, key):
    configure(DUB_SETTINGS, _response(key))

    result = show(ctx)

    assert result is True
    render_error_mock.assert_not_called()
    assert _identity(_episode(view_mock)) == GERMAN


@pytest.mark.parametrize(("show", "key"), SWITCHING_VIEWS)
def test_switched_entry_keeps_title_and_series_but_drops_playhead(ctx, configure, view_mock, show, key):
    """Deliberate change (review 2026-10-05): the listed progress belongs to the old id and must not be shown for
    the new id; playhead 0 lets view.complement_listables fetch the progress of the new id."""
    configure(DUB_SETTINGS, _response(key))
    expected = EpisodeData(_watchlist_episode_item())

    show(ctx)

    episode = _episode(view_mock)
    assert episode.title == expected.title
    assert episode.playhead == 0
    assert episode.playcount == 0
    assert episode.duration == expected.duration
    assert episode.series_id == expected.series_id


@pytest.mark.parametrize(("show", "key"), SWITCHING_VIEWS)
@pytest.mark.parametrize("settings", [FILTER_OFF_SETTINGS, SUBS_AND_DUBS_SETTINGS], ids=["filter_off", "subs_dubs"])
def test_entry_keeps_own_version(ctx, configure, view_mock, show, key, settings):
    """Filter off: no switch. Subs and dubs: the own ja-JP original is allowed and stays (Issue #136)."""
    configure(settings, _response(key))

    show(ctx)

    episode = _episode(view_mock)
    assert _identity(episode) == OWN
    assert episode.playhead == PLAYHEAD


def test_history_does_not_switch(ctx, configure, view_mock):
    """The history shows what was actually watched (decision 7.9)."""
    configure(DUB_SETTINGS, _response("data"))

    result = controller.show_history(ctx)

    assert result is True
    episode = _episode(view_mock)
    assert _identity(episode) == OWN
    assert episode.playhead == PLAYHEAD


UNWATCHED_FIRST_BIT = 32
HIDE_WATCHED_BIT = 64
REMOVE_BIT = 128
WATCHED_PLAYHEAD = 1400  # above 90 % of the fixture episode's duration


@pytest.fixture
def kodi(ctx, monkeypatch, render_error_mock):
    """Real view module with only its output functions replaced, so that options stay real integers."""
    mocks = SimpleNamespace(
        add_listables=MagicMock(),
        add_item=MagicMock(),
        end_of_directory=MagicMock(),
        add_next_page_item=MagicMock(),
        render_error=render_error_mock,
    )
    for name in ("add_listables", "add_item", "end_of_directory"):
        monkeypatch.setattr(controller.view, name, getattr(mocks, name))
    monkeypatch.setattr(controller, "add_next_page_item", mocks.add_next_page_item)
    monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
    monkeypatch.setattr(ctx.args, "subtitle_fallback", "en-US")
    monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: "false")
    monkeypatch.setattr(ctx.args, "get_arg", lambda key, default=None, *args, **kwargs: default)
    return mocks


def _entry(entry_id, playhead=0):
    item = _watchlist_episode_item()
    item["panel"]["id"] = entry_id
    item["playhead"] = playhead
    return item


def _set_url_args(ctx, monkeypatch, **url_args):
    monkeypatch.setattr(ctx.args, "get_arg", lambda key, default=None, *args, **kwargs: url_args.get(key, default))


def _listed_ids(kodi):
    kodi.add_listables.assert_called_once()
    return [listable.id for listable in kodi.add_listables.call_args.kwargs["listables"]]


@pytest.mark.parametrize(
    ("show", "key", "own_options"),
    [
        pytest.param(controller.show_resume_episodes, "data", HIDE_WATCHED_BIT, id="resume_hides_watched"),
        pytest.param(
            controller.show_queue,
            "items",
            UNWATCHED_FIRST_BIT | REMOVE_BIT,
            id="queue_lists_unwatched_first_and_offers_removal",
        ),
    ],
)
def test_view_passes_its_options(ctx, kodi, show, key, own_options):
    ctx.api.make_request.return_value = _response(key)

    show(ctx)

    options = kodi.add_listables.call_args.kwargs["options"]
    view = controller.view
    assert options == view.OPT_CTX_SEASONS | view.OPT_CTX_EPISODES | own_options


def test_unwatched_first_option_replaces_experimental_sort_option():
    assert controller.view.OPT_UNWATCHED_FIRST == UNWATCHED_FIRST_BIT
    assert not hasattr(controller.view, "OPT_SORT_EPISODES_EXPERIMENTAL")


def test_hide_watched_option_has_its_own_bit():
    assert controller.view.OPT_HIDE_WATCHED == HIDE_WATCHED_BIT


def test_history_neither_sorts_nor_hides(ctx, kodi):
    ctx.api.make_request.return_value = _response("data")

    controller.show_history(ctx)

    options = kodi.add_listables.call_args.kwargs.get("options", 0)
    assert options & (UNWATCHED_FIRST_BIT | HIDE_WATCHED_BIT) == 0


@pytest.mark.parametrize(
    ("url_args", "start"),
    [({}, 0), ({"offset": 50}, 50), ({"offset": 100}, 100)],
    ids=["without_offset", "offset_50", "offset_100"],
)
def test_resume_sends_one_request_per_page(ctx, kodi, monkeypatch, url_args, start):
    _set_url_args(ctx, monkeypatch, **url_args)
    ctx.api.make_request.return_value = {"data": [_entry("A")] * 50, "total": 500}

    result = controller.show_resume_episodes(ctx)

    assert result is True
    ctx.api.make_request.assert_called_once()
    assert ctx.api.make_request.call_args.kwargs["params"] == {"n": 50, "start": start, "locale": "de-DE"}
    assert len(_listed_ids(kodi)) == 50


@pytest.mark.parametrize("playhead", [0, WATCHED_PLAYHEAD], ids=["all_unwatched", "all_watched"])
@pytest.mark.parametrize(
    ("offset", "total", "received", "has_next"),
    [
        (0, 51, 50, True),
        (0, 50, 50, False),
        (50, 101, 50, True),
        (50, 100, 50, False),
        (100, 151, 50, True),
        (100, 150, 50, False),
        (100, 120, 20, False),
    ],
    ids=[
        "page_1_one_left",
        "page_1_full_and_last",
        "page_2_one_left",
        "page_2_full_and_last",
        "page_3_one_left",
        "page_3_full_and_last",
        "page_3_partial_and_last",
    ],
)
def test_resume_next_page_only_while_entries_are_left(
    ctx, kodi, monkeypatch, offset, total, received, has_next, playhead
):
    _set_url_args(ctx, monkeypatch, offset=offset, mode="resume")
    ctx.api.make_request.return_value = {"data": [_entry("A", playhead)] * received, "total": total}

    controller.show_resume_episodes(ctx)

    if has_next:
        kodi.add_next_page_item.assert_called_once_with(ctx, offset=offset + 50, mode="resume")
    else:
        kodi.add_next_page_item.assert_not_called()


def test_resume_reads_offset_from_url_and_links_next_page(ctx, monkeypatch):
    """Real Args and real next page entry: the offset arrives as text in the URL and must be used as a number."""
    addon_url = "plugin://plugin.video.crunchyroll"
    args = Args.from_argv([f"{addon_url}/menu/resume/offset/50", "1", ""])
    monkeypatch.setattr(args.addon, "getSetting", lambda name: "false")
    plugin = MagicMock()
    monkeypatch.setattr(controller.view, "xbmcplugin", plugin)
    monkeypatch.setattr(controller.view, "add_listables", MagicMock())
    ctx.api.make_request.return_value = {"data": [_entry("A")] * 50, "total": 101}

    controller.show_resume_episodes(PluginContext(api=ctx.api, args=args, monitor=ctx.monitor))

    start = ctx.api.make_request.call_args.kwargs["params"]["start"]
    assert isinstance(start, int)
    assert start == 50
    plugin.addDirectoryItem.assert_called_once()
    assert plugin.addDirectoryItem.call_args.kwargs["url"] == f"{addon_url}/menu/resume/offset/100"


def test_resume_next_page_counts_raw_entries(ctx, kodi):
    """An entry of unknown type is not listed, but it was received."""
    unknown = {"panel": {"type": "mystery", "id": "X"}}
    ctx.api.make_request.return_value = {"data": [_entry("A"), unknown], "total": 2}

    controller.show_resume_episodes(ctx)

    assert _listed_ids(kodi) == ["A"]
    kodi.add_next_page_item.assert_not_called()


def test_resume_without_entries_is_an_empty_listing(ctx, kodi):
    ctx.api.make_request.return_value = {"data": [], "total": 0}

    result = controller.show_resume_episodes(ctx)

    assert result is True
    assert _listed_ids(kodi) == []
    kodi.add_next_page_item.assert_not_called()


@pytest.mark.parametrize("error_response", [None, {"error": "boom"}], ids=["no_response", "error_key"])
def test_resume_error_renders_error_only(ctx, kodi, error_response):
    ctx.api.make_request.return_value = error_response

    result = controller.show_resume_episodes(ctx)

    assert result is False
    ctx.api.make_request.assert_called_once()
    kodi.render_error.assert_called_once_with(ctx)
    kodi.add_listables.assert_not_called()
    kodi.add_next_page_item.assert_not_called()
    kodi.end_of_directory.assert_not_called()


@pytest.mark.parametrize(("show", "key"), SWITCHING_VIEWS)
def test_view_hands_all_entries_over_in_api_order(ctx, kodi, show, key):
    """Sorting and hiding happen in view.add_listables, after the progress is complete; not in the controller."""
    entries = [_entry("A", WATCHED_PLAYHEAD), _entry("B"), _entry("C")]
    ctx.api.make_request.return_value = {key: entries, "total": 3}

    show(ctx)

    assert _listed_ids(kodi) == ["A", "B", "C"]


def _fixture_response(name):
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        return json.load(f)[name]["response"]


@pytest.mark.parametrize(
    ("show", "url_args", "response"),
    [
        pytest.param(controller.show_history, {}, _response("data"), id="history"),
        pytest.param(controller.show_resume_episodes, {}, _response("data"), id="resume"),
        pytest.param(
            controller.search_anime, {"search": "x"}, {"items": [_response("items")], "total": 1}, id="search"
        ),
        pytest.param(controller.list_filter, {"category_filter": "popularity"}, _response("items"), id="category"),
        pytest.param(controller.list_anime_seasons, {"season_filter": "x"}, _response("items"), id="anime_season"),
        pytest.param(controller.crunchylists_item, {"crunchylists_item_id": "x"}, _response("data"), id="crunchylist"),
        pytest.param(controller.view_season, {"series_id": "x"}, _fixture_response("seasons_V1"), id="seasons"),
        pytest.param(
            controller.view_episodes, {"season_id": "x"}, _fixture_response("episodes_GY19CPGQ9_V3"), id="episodes"
        ),
    ],
)
def test_other_lists_do_not_offer_removal(ctx, kodi, monkeypatch, show, url_args, response):
    _set_url_args(ctx, monkeypatch, **url_args)
    ctx.api.make_request.return_value = response

    show(ctx)

    assert _listed_ids(kodi)
    assert kodi.add_listables.call_args.kwargs.get("options", 0) & REMOVE_BIT == 0
