"""
Missing values of a single episode or movie must not break a whole list.
"""

import asyncio
import copy
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import xbmc

from resources.lib import presentation
from resources.lib.context import PluginContext
from resources.lib.models.content import EpisodeData, MovieData
from resources.lib.models.exceptions import CrunchyrollError
from resources.lib.utils.api_data import get_listables_from_response, get_stream_id_from_item

MISSING = object()

VALID_STREAMS_LINK = "/content/v2/cms/videos/STREAM1/streams"


PANEL_KEYS = ("channel_id", "description", "id", "images", "slug", "slug_title", "streams_link", "title")


def versioned_episodes():
    """flat content/v2 episodes"""
    with open(Path(__file__).parent.parent / "fixtures" / "version_responses.json") as f:
        return copy.deepcopy(json.load(f)["episodes_GYE5CQNJ2_V2"]["response"]["data"])


def episode_item():
    return versioned_episodes()[0]


def wrap_in_panel(episode):
    """the shape of history and watchlist items: episode wrapped in a panel, playhead on top level"""
    panel = {key: episode[key] for key in PANEL_KEYS}
    panel["type"] = "episode"
    panel["episode_metadata"] = {key: value for key, value in episode.items() if key not in PANEL_KEYS}
    return {"panel": panel, "playhead": 1414}


def history_item():
    return wrap_in_panel(episode_item())


def movie_item():
    return {
        "id": "MOVIE1",
        "type": "movie",
        "title": "Movie",
        "movie_metadata": {"movie_listing_title": "Movie Listing", "duration_ms": 5400000},
        "streams_link": VALID_STREAMS_LINK,
    }


def change(target, key, value):
    if value is MISSING:
        target.pop(key, None)
    else:
        target[key] = value


def episode_with(key, value):
    item = episode_item()
    assert key in item
    change(item, key, value)
    return EpisodeData(item)


def movie_with_metadata(key, value):
    item = movie_item()
    change(item["movie_metadata"], key, value)
    return MovieData(item)


def build_episode():
    return EpisodeData(episode_item())


def build_movie():
    return MovieData(movie_item())


BUILDERS = pytest.mark.parametrize("build", [build_episode, build_movie], ids=["episode", "movie"])


@pytest.fixture
def listable_args():
    args = MagicMock()
    args.addon.getSetting.return_value = "false"
    return args


@pytest.fixture
def list_item(monkeypatch):
    """ListItem as on Kodi 19: its video info tag has no setters."""
    item = MagicMock()
    item.getVideoInfoTag.return_value = MagicMock(spec=[])
    monkeypatch.setattr(presentation.xbmcgui, "ListItem", MagicMock(return_value=item))
    return item


def properties_of(item):
    return {c.args[0]: c.args[1] for c in item.setProperty.call_args_list}


class TestRecalcPlaycount:
    """current behaviour: watched means more than 90 full percent"""

    @BUILDERS
    @pytest.mark.parametrize(
        "playhead,expected",
        [(890, 0), (900, 0), (905, 0), (910, 1)],
        ids=["under", "at-limit", "over-but-truncated", "over"],
    )
    def test_limit(self, build, playhead, expected):
        playable = build()
        playable.duration = 1000
        playable.playhead = playhead
        playable.playcount = 1 - expected

        playable.recalc_playcount()

        assert playable.playcount == expected

    @pytest.mark.parametrize(
        "item,data_class", [(episode_item(), EpisodeData), (movie_item(), MovieData)], ids=["episode", "movie"]
    )
    def test_applied_on_construction(self, item, data_class):
        meta = item.get("movie_metadata") or item
        item["playhead"] = int(meta["duration_ms"] / 1000)

        assert data_class(item).playcount == 1


class TestMissingDuration:
    @pytest.mark.parametrize("value", [MISSING, None, 0], ids=["missing", "null", "zero"])
    @pytest.mark.parametrize("build_with", [episode_with, movie_with_metadata], ids=["episode", "movie"])
    def test_object_is_built(self, build_with, value):
        playable = build_with("duration_ms", value)

        assert playable.duration == 0
        assert playable.playcount == 0

    @pytest.mark.parametrize("value", [MISSING, None, 0], ids=["missing", "null", "zero"])
    @pytest.mark.parametrize("kind", ["episode", "movie"])
    def test_no_resume_position_despite_playhead(self, list_item, kind, value):
        item = episode_item() if kind == "episode" else movie_item()
        change(item if kind == "episode" else item["movie_metadata"], "duration_ms", value)
        item["playhead"] = 50
        playable = EpisodeData(item) if kind == "episode" else MovieData(item)

        presentation.present_listable(playable)

        assert playable.playcount == 0
        properties = properties_of(list_item)
        assert properties["TotalTime"] == "0.0"
        assert "ResumeTime" not in properties

    @pytest.mark.parametrize("build_with", [episode_with, movie_with_metadata], ids=["episode", "movie"])
    def test_no_resume_position_after_playhead_update(self, list_item, build_with):
        playable = build_with("duration_ms", 0)

        playable.update_playcount_from_playhead({"playhead": 50})
        presentation.present_listable(playable)

        assert playable.playcount == 0
        properties = properties_of(list_item)
        assert properties["TotalTime"] == "0.0"
        assert "ResumeTime" not in properties


class TestNullPlayhead:
    @pytest.mark.parametrize(
        "item,data_class", [(episode_item(), EpisodeData), (movie_item(), MovieData)], ids=["episode", "movie"]
    )
    def test_null_in_data(self, item, data_class):
        item["playhead"] = None

        assert data_class(item).playhead == 0

    @staticmethod
    def watched(build):
        playable = build()
        playable.playhead = int(playable.duration * 0.95)
        playable.recalc_playcount()
        assert playable.playcount == 1
        return playable

    @BUILDERS
    @pytest.mark.parametrize("data", [{"playhead": None}, {}], ids=["null", "missing"])
    def test_update_without_playhead(self, list_item, build, data):
        playable = self.watched(build)

        playable.update_playcount_from_playhead(data)

        assert playable.playhead == 0
        assert playable.playcount == 0
        presentation.present_listable(playable)
        assert "ResumeTime" not in properties_of(list_item)

    @BUILDERS
    @pytest.mark.parametrize(
        "data",
        [{"playhead": None, "fully_watched": True}, {"fully_watched": True}],
        ids=["null", "missing"],
    )
    def test_update_without_playhead_fully_watched(self, list_item, build, data):
        playable = build()

        playable.update_playcount_from_playhead(data)

        assert playable.playhead == 0
        assert playable.playcount == 1
        presentation.present_listable(playable)


class TestMissingTitle:
    @pytest.mark.parametrize("value", [MISSING, None], ids=["missing", "null"])
    @pytest.mark.parametrize(
        "build_with,key",
        [(episode_with, "title"), (movie_with_metadata, "movie_listing_title")],
        ids=["episode", "movie"],
    )
    def test_title_unformatted_is_empty(self, build_with, key, value):
        assert build_with(key, value).title_unformatted == ""


NO_LINK_VARIANTS = {
    "both-missing": {},
    "streams_link-null": {"streams_link": None},
    "streams_link-empty": {"streams_link": ""},
    "streams_link-without-match": {"streams_link": "/content/v2/cms/objects/X"},
    "links-null": {"__links__": None},
    "links-empty": {"__links__": {}},
    "streams-null": {"__links__": {"streams": None}},
    "streams-empty": {"__links__": {"streams": {}}},
    "href-null": {"__links__": {"streams": {"href": None}}},
    "href-without-match": {"__links__": {"streams": {"href": "/content/v2/cms/objects/X"}}},
    "both-null": {"__links__": None, "streams_link": None},
}


class TestStreamIdFromItem:
    @pytest.mark.parametrize("item", NO_LINK_VARIANTS.values(), ids=NO_LINK_VARIANTS.keys())
    def test_no_link_raises_crunchyroll_error(self, item):
        with pytest.raises(CrunchyrollError):
            get_stream_id_from_item(item)

    @pytest.mark.parametrize(
        "item",
        [
            {"__links__": None, "streams_link": VALID_STREAMS_LINK},
            {"__links__": {"streams": None}, "streams_link": VALID_STREAMS_LINK},
            {"__links__": {"streams": {"href": VALID_STREAMS_LINK}}, "streams_link": None},
        ],
        ids=["links-null", "streams-null", "streams_link-null"],
    )
    def test_the_other_link_is_still_used(self, item):
        assert get_stream_id_from_item(item) == "STREAM1"


def break_stream_link(item, replacement):
    """remove the stream link of a list item, then apply the replacement keys"""
    holder = item.get("panel", item)
    assert "streams_link" in holder or "__links__" in holder
    holder.pop("streams_link", None)
    holder.pop("__links__", None)
    holder.update(replacement)
    return holder["id"]


def watchlist_items():
    """unlike history, the watchlist carries its stream link in __links__"""
    items = [wrap_in_panel(episode) for episode in versioned_episodes()[:3]]
    for item in items:
        href = item["panel"].pop("streams_link")
        item["panel"]["__links__"] = {"streams": {"href": href}}
    return items


def content_v2_items():
    return versioned_episodes()[:3]


def movie_items():
    return [dict(movie_item(), id=f"MOVIE{number}") for number in range(3)]


class TestListSkipsEntriesWithoutStreamLink:
    @pytest.mark.parametrize(
        "replacement",
        [{}, {"streams_link": None}, {"__links__": None}],
        ids=["missing", "streams_link-null", "links-null"],
    )
    @pytest.mark.parametrize(
        "load,hint,type_name",
        [
            (content_v2_items, "episode", "episode"),
            (watchlist_items, None, "episode"),
            (movie_items, None, "movie"),
        ],
        ids=["content_v2", "watchlist", "movie"],
    )
    def test_only_the_broken_entry_is_skipped(self, listable_args, load, hint, type_name, replacement):
        items = load()
        expected_ids = [items[0].get("panel", items[0])["id"], items[2].get("panel", items[2])["id"]]
        broken_id = break_stream_link(items[1], replacement)

        with patch.object(xbmc, "log") as log:
            listables = get_listables_from_response(items, item_type_hint=hint, args=listable_args)

        assert [listable.id for listable in listables] == expected_ids
        warnings = [c.args[0] for c in log.call_args_list if len(c.args) > 1 and c.args[1] is xbmc.LOGWARNING]
        assert len(warnings) == 1
        assert type_name in warnings[0]
        assert broken_id in warnings[0]

    def test_other_errors_are_not_swallowed(self, listable_args):
        with patch("resources.lib.utils.api_data.EpisodeData", side_effect=TypeError("programming error")):
            with pytest.raises(TypeError, match="programming error"):
                get_listables_from_response([episode_item()], item_type_hint="episode", args=listable_args)


class TestPlaybackWithoutUsableObject:
    @staticmethod
    def gather(objects_response):
        from resources.lib.videostream import VideoStream

        args = MagicMock()
        args.get_arg = MagicMock(return_value="episode-123")
        args.addon.getSetting.return_value = "false"
        stream = VideoStream(PluginContext(api=MagicMock(), args=args, monitor=MagicMock()))
        stream._get_stream_data_from_api = AsyncMock(return_value={"url": "https://example.com/stream.mpd"})
        stream._get_skip_events = AsyncMock(return_value={})

        with patch("resources.lib.videostream.refresh_expiring_token"), patch(
            "resources.lib.videostream.get_playheads_from_api", AsyncMock(return_value={})
        ), patch("resources.lib.videostream.get_cms_object_data_by_ids", AsyncMock(return_value=objects_response)):
            return asyncio.run(stream._gather_async_data())

    def test_usable_object_becomes_playable_item(self):
        result = self.gather({"episode-123": history_item()["panel"]})

        assert isinstance(result["playable_item"], EpisodeData)

    def test_object_without_stream_link(self):
        item = history_item()["panel"]
        break_stream_link(item, {})

        with pytest.raises(CrunchyrollError, match="Failed to load episode data"):
            self.gather({"episode-123": item})

    def test_empty_objects_response(self):
        with pytest.raises(CrunchyrollError, match="Failed to load episode data"):
            self.gather({})
