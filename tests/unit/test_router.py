"""
Unit tests for resources.lib.router.

The season_view_audio route carries the audio locale of the chosen season version
from the seasons list to view_episodes. The season_view_wanted route carries an episode's own
season and audio to the click-time resolver of the wanted season version (decision 7.8).

The search_with_offset route carries the search term to the next search page. Values are encoded so that
models.args.Args, which decodes them with unquote_plus, gets the original value back.
"""

import copy
import json
from pathlib import Path
from urllib.parse import unquote_plus

import pytest

from resources.lib import presentation, router
from resources.lib.models.content import SeasonData

SERIES_ID = "GQWH0M1J3"
DE_ID = "GY19CPGQ9"


def _seasons_v1_item(season_id):
    fixtures = Path(__file__).parent.parent / "fixtures"
    with open(fixtures / "version_responses.json") as f:
        items = json.load(f)["seasons_V1"]["response"]["data"]
    return copy.deepcopy(next(item for item in items if item["id"] == season_id))


class TestExtractUrlParams:
    def test_season_view_audio_route_resolves(self):
        params = router.extract_url_params("/series/S1/GY19CPGQ9/audio/de-DE")

        assert params == {
            "series_id": "S1",
            "season_id": "GY19CPGQ9",
            "audio_locale": "de-DE",
            "mode": "episodes",
            "current_route": "season_view_audio",
        }

    def test_season_view_audio_route_with_non_alphabetic_region(self):
        params = router.extract_url_params("/series/S1/GR9PC2GZ8/audio/es-419")

        assert params["current_route"] == "season_view_audio"
        assert params["audio_locale"] == "es-419"

    def test_old_season_view_url_still_resolves(self):
        params = router.extract_url_params("/series/S1/GY19CPGQ9")

        assert params == {
            "series_id": "S1",
            "season_id": "GY19CPGQ9",
            "mode": "episodes",
            "current_route": "season_view",
        }

    def test_offset_route_unaffected(self):
        params = router.extract_url_params("/series/S1/GY19CPGQ9/offset/2")

        assert params == {
            "series_id": "S1",
            "season_id": "GY19CPGQ9",
            "offset": "2",
            "mode": "episodes",
            "current_route": "season_view_with_offset",
        }

    def test_season_view_wanted_route_resolves(self):
        params = router.extract_url_params("/series/S/GS00374452ENUS/audio/en-US/wanted")

        assert params == {
            "series_id": "S",
            "season_id": "GS00374452ENUS",
            "audio_locale": "en-US",
            "mode": "season_wanted",
            "current_route": "season_view_wanted",
        }

    def test_season_view_audio_does_not_collide_with_wanted_route(self):
        params = router.extract_url_params("/series/S/X/audio/de-DE")

        assert params["mode"] == "episodes"
        assert params["current_route"] == "season_view_audio"


class TestBuildPathFromSeasonData:
    def test_season_with_audio_locale_builds_audio_route(self):
        season = SeasonData(_seasons_v1_item(DE_ID))

        assert season.audio_locale == "de-DE"
        assert router.build_path(season.get_info()) == f"/series/{SERIES_ID}/{DE_ID}/audio/de-DE"

    def test_season_without_audio_locale_builds_season_view(self):
        item = _seasons_v1_item(DE_ID)
        item["audio_locale"] = None
        season = SeasonData(item)

        assert router.build_path(season.get_info()) == f"/series/{SERIES_ID}/{DE_ID}"

    def test_create_path_from_named_route(self):
        path = router.create_path_from_route(
            "season_view_audio", {"series_id": "S1", "season_id": DE_ID, "audio_locale": "de-DE"}
        )

        assert path == f"/series/S1/{DE_ID}/audio/de-DE"

    def test_create_path_from_wanted_route_round_trips(self):
        args = {"series_id": "G24H1N3MP", "season_id": "GS00374452ENUS", "audio_locale": "en-US"}

        path = router.create_path_from_route("season_view_wanted", args)

        assert path == "/series/G24H1N3MP/GS00374452ENUS/audio/en-US/wanted"
        params = router.extract_url_params(path)
        assert params["current_route"] == "season_view_wanted"
        assert params["mode"] == "season_wanted"
        assert {key: params[key] for key in args} == args


class TestSearchRoutes:
    def test_search_with_offset_route_resolves(self):
        params = router.extract_url_params("/menu/search/search/frieren/offset/50")

        assert params == {
            "mode": "search",
            "search": "frieren",
            "offset": "50",
            "current_route": "search_with_offset",
        }

    def test_search_args_build_search_with_offset_path(self):
        path = router.build_path({"mode": "search", "search": "frieren", "offset": 50})

        assert path == "/menu/search/search/frieren/offset/50"

    def test_first_search_page_url_still_resolves(self):
        params = router.extract_url_params("/menu/search")

        assert params == {"mode": "search", "current_route": "main_submenu"}

    def test_old_search_offset_url_still_resolves(self):
        params = router.extract_url_params("/menu/search/offset/50")

        assert params == {"mode": "search", "offset": "50", "current_route": "main_submenu_with_offset"}


@pytest.mark.parametrize(
    "value",
    ["one piece", "Fate/Zero", "C++", "100%", "Re:Zero & more?", "Übel Blatt", "進撃の巨人", "{offset}"],
    ids=["space", "slash", "plus", "percent", "reserved", "umlaut", "japanese", "placeholder"],
)
def test_path_values_are_encoded_for_args(value):
    path = router.create_path_from_route("genre_submenu_with_offset", {"mode": "genre", "genre": value, "offset": 50})

    assert path == f"/menu/genre/{presentation.quote_value(value)}/offset/50"
    params = router.extract_url_params(path)
    assert unquote_plus(params["genre"]) == value


@pytest.mark.parametrize(
    ("route_name", "args", "expected"),
    [
        (
            "video_episode_play",
            {"series_id": "GQWH0M1J3", "episode_id": "GE00380136JAJP", "stream_id": "GE00380136JAJPV"},
            "/video/GQWH0M1J3/GE00380136JAJP/GE00380136JAJPV",
        ),
        ("video_movie_play", {"episode_id": "G62PEZ2E6", "stream_id": "G9DUE0QZ1"}, "/video/G62PEZ2E6/G9DUE0QZ1"),
        ("series_view", {"series_id": "GQWH0M1J3"}, "/series/GQWH0M1J3"),
        (
            "season_view_audio",
            {"series_id": "GQWH0M1J3", "season_id": "GY19CPGQ9", "audio_locale": "es-419"},
            "/series/GQWH0M1J3/GY19CPGQ9/audio/es-419",
        ),
        ("crunchylist_view", {"crunchylists_item_id": "a1b2-c3_d4"}, "/crunchylist/a1b2-c3_d4"),
        ("profiles_view", {"mode": "profiles_list"}, "/profiles/profiles_list"),
    ],
    ids=["video_episode", "video_movie", "series", "season_audio", "crunchylist", "profiles"],
)
def test_existing_paths_are_unchanged(route_name, args, expected):
    assert router.create_path_from_route(route_name, args) == expected


@pytest.mark.parametrize(
    ("current_url", "next_item", "expected"),
    [
        (
            "/menu/genre/anime/category/action",
            {"offset": 50, "mode": "genre", "category_filter": "action"},
            "/menu/genre/anime/category/action/offset/50",
        ),
        (
            "/menu/popular/anime/category/popularity/offset/50",
            {"offset": 100, "mode": "popular", "category_filter": "popularity"},
            "/menu/popular/anime/category/popularity/offset/100",
        ),
        (
            "/menu/newest/drama/category/newly_added",
            {"offset": 50, "mode": "newest", "category_filter": "newly_added"},
            "/menu/newest/drama/category/newly_added/offset/50",
        ),
        (
            "/menu/season/anime/season/winter-2024",
            {"offset": 50, "mode": "season"},
            "/menu/season/anime/season/winter-2024/offset/50",
        ),
        ("/menu/history", {"offset": 2, "mode": "history"}, "/menu/history/offset/2"),
        ("/menu/resume/offset/50", {"offset": 100, "mode": "resume"}, "/menu/resume/offset/100"),
    ],
    ids=["genre_category", "popular", "newest", "season", "history", "resume"],
)
def test_next_page_path_of_other_lists_is_unchanged(current_url, next_item, expected):
    """view.add_item builds the URL from the current URL args, overwritten by the item's own values."""
    path_params = {**router.extract_url_params(current_url), **next_item}

    assert router.build_path(path_params) == expected
