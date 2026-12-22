"""
Unit tests for the "unwatched first" order and the hiding of watched entries in view.add_listables, run with the
real complement_listables so that progress which only arrives through the playheads response is respected.

ctx.args is the shared module-level mock from conftest, so every attribute change goes through monkeypatch.
"""

import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import resources.lib.controller as controller
import resources.lib.view as view
from resources.lib.models.base import ListableItem
from resources.lib.models.content import EpisodeData

ADDONURL = "plugin://plugin.video.crunchyroll"
LISTED_WATCHED = 1400  # playhead above 90 % of the fixture episode's duration

DUB_SETTINGS = {
    "filter_dubs_by_language": "true",
    "show_dubs_by_language": "true",
    "show_dubs_by_language_fallback": "true",
}


def _item(entry_id, playhead=0, german_id=None):
    """Watchlist item from the versioned fixture under its own id, optionally with its own de-DE version."""
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        item = copy.deepcopy(json.load(f)["watchlist_episode_item"])
    item["panel"]["id"] = entry_id
    item["playhead"] = playhead
    for version in item["panel"]["episode_metadata"]["versions"]:
        if version["audio_locale"] == "de-DE" and german_id:
            version["guid"] = german_id
    return item


class _WithoutPlaycount(ListableItem):
    def __init__(self, entry_id):
        super().__init__()
        self.id = entry_id

    def get_info(self):
        return {"title": self.id, "mode": "seasons"}


@pytest.fixture
def kodi(ctx, monkeypatch):
    """Mocked Kodi output; every ListItem remembers the id of its listable."""
    plugin = MagicMock()
    monkeypatch.setattr(view, "xbmcplugin", plugin)
    monkeypatch.setattr(ListableItem, "to_item", lambda self, addon=None: MagicMock(entry_id=self.id))
    monkeypatch.setattr(ctx.args, "addonurl", ADDONURL)
    monkeypatch.setattr(ctx.args, "argv", [ADDONURL, "1", ""])
    monkeypatch.setattr(ctx.args, "args", {})
    monkeypatch.setattr(ctx.args, "subtitle", "de-DE")
    monkeypatch.setattr(ctx.args, "subtitle_fallback", "en-US")
    monkeypatch.setattr(ctx.args, "get_arg", lambda key, default=None, *args, **kwargs: default)
    monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: "false")
    return plugin


def _rendered_ids(plugin):
    return [call.kwargs["listitem"].entry_id for call in plugin.addDirectoryItem.call_args_list]


def _serve(ctx, fully_watched=(), list_response=None):
    """Mock the API: playheads report the given ids as watched, the objects lookup finds nothing."""
    ctx.api.WATCHLIST_LIST_ENDPOINT = "watchlist/{}"
    ctx.api.RESUME_ENDPOINT = "resume/{}"
    ctx.api.OBJECTS_BY_ID_LIST_ENDPOINT = "objects/{}"
    ctx.api.make_request.side_effect = lambda **kwargs: (
        {"data": []} if kwargs["url"].startswith("objects/") else list_response
    )
    ctx.api.make_scraper_request.return_value = {
        "data": [{"content_id": entry_id, "playhead": 10, "fully_watched": True} for entry_id in fully_watched]
    }


def _mixed_listables():
    return [
        EpisodeData(_item("from_playheads")),
        EpisodeData(_item("open_1")),
        EpisodeData(_item("listed_watched", LISTED_WATCHED)),
        _WithoutPlaycount("no_playcount"),
        EpisodeData(_item("open_2", 100)),
    ]


def test_add_listables_splits_on_playcount_after_complement(ctx, kodi):
    _serve(ctx, fully_watched=["from_playheads"])

    view.add_listables(ctx, _mixed_listables(), is_folder=False, options=view.OPT_UNWATCHED_FIRST)

    assert _rendered_ids(kodi) == ["open_1", "no_playcount", "open_2", "from_playheads", "listed_watched"]


def test_add_listables_hides_watched_after_complement(ctx, kodi):
    _serve(ctx, fully_watched=["from_playheads"])

    view.add_listables(ctx, _mixed_listables(), is_folder=False, options=view.OPT_HIDE_WATCHED)

    assert _rendered_ids(kodi) == ["open_1", "no_playcount", "open_2"]


def test_add_listables_without_option_keeps_order_and_entries(ctx, kodi):
    _serve(ctx, fully_watched=["from_playheads"])

    view.add_listables(ctx, _mixed_listables(), is_folder=False, options=view.OPT_CTX_SEASONS)

    assert _rendered_ids(kodi) == ["from_playheads", "open_1", "listed_watched", "no_playcount", "open_2"]


@pytest.mark.parametrize(
    ("show", "key", "expected"),
    [
        (controller.show_resume_episodes, "data", ["B-de", "C-de"]),
        (controller.show_queue, "items", ["B-de", "C-de", "A-de"]),
    ],
    ids=["resume_hides", "queue_moves_down"],
)
def test_progress_of_the_switched_version_decides(ctx, kodi, monkeypatch, show, key, expected):
    monkeypatch.setattr(ctx.args.addon, "getSetting", lambda name: DUB_SETTINGS.get(name, "false"))
    items = [
        _item("A", 0, german_id="A-de"),
        _item("B", LISTED_WATCHED, german_id="B-de"),
        _item("C", 0, german_id="C-de"),
    ]
    _serve(ctx, fully_watched=["A-de"], list_response={key: items, "total": len(items)})

    show(ctx)

    assert _rendered_ids(kodi) == expected
