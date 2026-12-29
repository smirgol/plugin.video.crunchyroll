"""
Unit tests for the 'episodes' and 'remove from queue' context menu entries built by view.add_listables.

Episode items with the language filter on and a known audio locale link to the season_view_wanted
route with their own season and audio; the wanted season version is resolved at click time (decision 7.8).
Otherwise items link to their own version: season_view_audio with a known audio locale, else season_view.
ctx.args is the shared module-level mock from conftest, so every attribute change goes through monkeypatch.
"""

import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import resources.lib.view as view
from resources.lib.models.base import ListableItem
from resources.lib.models.content import EpisodeData, MovieData, SeasonData

ADDONURL = "plugin://plugin.video.crunchyroll"
EPISODES_LABEL = "String_30046"
REMOVE_LABEL = "String_30068"
REMOVE_BIT = 128

DUB_SETTINGS = {
    "filter_dubs_by_language": "true",
    "show_dubs_by_language": "true",
    "show_dubs_by_language_fallback": "true",
}
SUBS_ONLY_SETTINGS = {
    "filter_dubs_by_language": "true",
    "show_subs_by_language": "true",
}
FILTER_OFF_SETTINGS = {"filter_dubs_by_language": "false"}


def _load_fixture(name):
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        return copy.deepcopy(json.load(f)[name])


def _seasons_v1_item(season_id):
    items = _load_fixture("seasons_V1")["response"]["data"]
    return next(item for item in items if item["id"] == season_id)


@pytest.fixture
def list_item():
    return MagicMock()


@pytest.fixture
def configure(ctx, monkeypatch, list_item):
    async def _no_complement(listables, api, args):
        return {"playheads": {}, "objects": {}, "watchlist": {}}

    monkeypatch.setattr(view, "complement_listables", _no_complement)
    monkeypatch.setattr(view, "xbmcplugin", MagicMock())
    monkeypatch.setattr(ListableItem, "to_item", lambda self, addon=None: list_item)
    monkeypatch.setattr(ctx.args, "addonurl", ADDONURL)
    monkeypatch.setattr(ctx.args, "argv", [ADDONURL, "1", ""])
    monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
    monkeypatch.setattr(ctx.args, "subtitle_fallback", "en-US")

    def _configure(settings):
        monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: settings.get(name, "false"))

    return _configure


def _episodes_action(ctx, list_item, listable):
    view.add_listables(ctx, [listable], is_folder=False, options=view.OPT_CTX_EPISODES)

    list_item.addContextMenuItems.assert_called_once()
    entries = list_item.addContextMenuItems.call_args.args[0]
    actions = [action for label, action in entries if label == EPISODES_LABEL]
    assert len(actions) == 1
    return actions[0]


def test_watchlist_episode_with_dub_settings_targets_wanted_resolver_with_own_version(ctx, configure, list_item):
    """Decision 7.8: the wanted version is resolved at click time from the season, not from the episode."""
    configure(DUB_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    action = _episodes_action(ctx, list_item, episode)

    assert action == f"Container.Update({ADDONURL}/series/GR9P57W96/GS00380130JAJP/audio/ja-JP/wanted)"


def test_episode_with_subs_only_settings_targets_wanted_resolver(ctx, configure, list_item):
    """The resolver route depends on the main filter switch, not on the individual show flags."""
    configure(SUBS_ONLY_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    action = _episodes_action(ctx, list_item, episode)

    assert action == f"Container.Update({ADDONURL}/series/GR9P57W96/GS00380130JAJP/audio/ja-JP/wanted)"


def test_english_episode_with_dub_settings_targets_wanted_resolver(ctx, configure, list_item):
    """Like episode 13 of Mushoku Tensei (Kodi log 2026-10-04): an en-US episode keeps its own season in the link."""
    configure(DUB_SETTINGS)
    item = _load_fixture("watchlist_episode_item")
    metadata = item["panel"]["episode_metadata"]
    metadata["season_id"] = "GS00380130ENUS"
    metadata["audio_locale"] = "en-US"
    episode = EpisodeData(item)

    action = _episodes_action(ctx, list_item, episode)

    assert action == f"Container.Update({ADDONURL}/series/GR9P57W96/GS00380130ENUS/audio/en-US/wanted)"


def test_watchlist_episode_with_filter_off_targets_own_version(ctx, configure, list_item):
    configure(FILTER_OFF_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    action = _episodes_action(ctx, list_item, episode)

    assert action == f"Container.Update({ADDONURL}/series/GR9P57W96/GS00380130JAJP/audio/ja-JP)"


def test_season_with_audio_locale_targets_own_version(ctx, configure, list_item):
    configure(DUB_SETTINGS)
    season = SeasonData(_seasons_v1_item("GY19CPGQ9"))

    action = _episodes_action(ctx, list_item, season)

    assert action == f"Container.Update({ADDONURL}/series/GQWH0M1J3/GY19CPGQ9/audio/de-DE)"


def test_season_without_audio_locale_targets_season_view(ctx, configure, list_item):
    configure(DUB_SETTINGS)
    item = _seasons_v1_item("GY19CPGQ9")
    item["audio_locale"] = None
    season = SeasonData(item)

    action = _episodes_action(ctx, list_item, season)

    assert action == f"Container.Update({ADDONURL}/series/GQWH0M1J3/GY19CPGQ9)"


def test_episode_without_audio_and_versions_targets_season_view(ctx, configure, list_item):
    configure(DUB_SETTINGS)
    item = _load_fixture("watchlist_episode_item")
    for key in ("audio_locale", "versions"):
        item["panel"]["episode_metadata"].pop(key)
    episode = EpisodeData(item)

    action = _episodes_action(ctx, list_item, episode)

    assert action == f"Container.Update({ADDONURL}/series/GR9P57W96/GS00380130JAJP)"


def _menu(ctx, list_item, listable, options):
    view.add_listables(ctx, [listable], is_folder=False, options=options)

    return [entry for call in list_item.addContextMenuItems.call_args_list for entry in call.args[0]]


def test_remove_entry_names_the_series_and_not_the_episode(ctx, configure, list_item, monkeypatch):
    configure(FILTER_OFF_SETTINGS)
    monkeypatch.setattr(ctx.args, "argv", [f"{ADDONURL}/menu/queue", "1", ""])
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    menu = _menu(ctx, list_item, episode, REMOVE_BIT)

    assert menu == [
        (REMOVE_LABEL, f"RunPlugin({ADDONURL}/menu/queue?mode=remove_from_queue&content_id=GR9P57W96)"),
    ]


def test_remove_entry_comes_last(ctx, configure, list_item):
    configure(FILTER_OFF_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))
    options = view.OPT_CTX_WATCHLIST | view.OPT_CTX_SEASONS | view.OPT_CTX_EPISODES | REMOVE_BIT

    menu = _menu(ctx, list_item, episode, options)

    assert [label for label, _ in menu] == ["String_30067", "String_30045", EPISODES_LABEL, REMOVE_LABEL]


@pytest.mark.parametrize("series_id", [None, ""])
def test_no_remove_entry_without_series_id(ctx, configure, list_item, series_id):
    """An entry without an id must not even offer a removal."""
    configure(FILTER_OFF_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))
    episode.series_id = series_id

    assert _menu(ctx, list_item, episode, REMOVE_BIT) == []


def test_no_remove_entry_for_movies(ctx, configure, list_item):
    configure(FILTER_OFF_SETTINGS)
    panel = {
        "id": "GMOVIE",
        "title": "A movie",
        "streams_link": "/content/v2/cms/videos/GSTREAM/streams",
        "movie_metadata": {"duration_ms": 1000},
    }
    movie = MovieData({"panel": panel})

    assert _menu(ctx, list_item, movie, REMOVE_BIT) == []


def test_no_remove_entry_without_the_option(ctx, configure, list_item):
    configure(FILTER_OFF_SETTINGS)
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    menu = _menu(ctx, list_item, episode, REMOVE_BIT - 1)

    assert menu
    assert REMOVE_LABEL not in [label for label, _ in menu]


def test_every_option_has_its_own_bit():
    options = {name: value for name, value in vars(view).items() if name.startswith("OPT_")}

    assert options.get("OPT_CTX_REMOVE_WATCHLIST") == REMOVE_BIT
    assert all(value > 0 and value & (value - 1) == 0 for value in options.values())
    assert len(set(options.values())) == len(options)
