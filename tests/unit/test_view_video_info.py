"""
Unit tests for the video info which view and the watchlist highlighting hand to a ListItem.

ctx.args is the shared module-level mock from conftest, so every attribute change goes through monkeypatch.
"""

import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import resources.lib.view as view
from resources.lib.models.base import ListableItem
from resources.lib.models.content import EpisodeData
from resources.lib.utils.api_data import highlight_list_item_title
from resources.lib.utils.formatting import format_short_episode_title

ADDONURL = "plugin://plugin.video.crunchyroll"


def _load_fixture(name):
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        return copy.deepcopy(json.load(f)[name])


@pytest.fixture
def list_item():
    """ListItem as on Kodi 19: its video info tag has no setters."""
    item = MagicMock()
    item.getVideoInfoTag.return_value = MagicMock(spec=[])
    return item


@pytest.fixture
def plugin(ctx, monkeypatch, list_item):
    monkeypatch.setattr(view, "xbmcplugin", MagicMock())
    monkeypatch.setattr(view.xbmcgui, "ListItem", MagicMock(return_value=list_item))
    monkeypatch.setattr(ctx.args, "addonurl", ADDONURL)
    monkeypatch.setattr(ctx.args, "argv", [ADDONURL, "1", ""])
    monkeypatch.setattr(ctx.args, "args", {})
    monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: "false")


@pytest.mark.parametrize("is_folder,mediatype", [(True, "tvshow"), (False, "episode")])
def test_add_item_sets_video_info(ctx, plugin, list_item, is_folder, mediatype):
    view.add_item(ctx, {"title": "Menu", "genre": "anime"}, is_folder=is_folder)

    list_item.setInfo.assert_called_once_with("video", {"title": "Menu", "genre": "anime", "mediatype": mediatype})


def test_add_listables_without_season_title_sets_short_episode_title(ctx, plugin, monkeypatch, list_item):
    async def _no_complement(listables, api, args):
        return {"playheads": {}, "objects": {}, "watchlist": {}}

    monkeypatch.setattr(view, "complement_listables", _no_complement)
    monkeypatch.setattr(ListableItem, "to_item", lambda self, addon=None: list_item)
    monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
    monkeypatch.setattr(ctx.args, "subtitle_fallback", "en-US")
    episode = EpisodeData(_load_fixture("watchlist_episode_item"))

    view.add_listables(ctx, [episode], is_folder=False, options=view.OPT_NO_SEASON_TITLE)

    title = format_short_episode_title(episode.episode, episode.title_unformatted)
    list_item.setInfo.assert_called_once_with("video", {"title": title})


def test_highlight_list_item_title_sets_colored_title(list_item):
    list_item.getLabel.return_value = "Item"

    highlight_list_item_title(list_item)

    list_item.setInfo.assert_called_once_with("video", {"title": "[COLOR orange]Item[/COLOR]"})
