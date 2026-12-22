"""Tests for passing video metadata and the resume position to a Kodi ListItem."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from resources.lib.kodi_compat.video_info import apply_video_info

PROJECT_ROOT = Path(__file__).parent.parent.parent

IMPORT_AS_FIRST_MODULE = """
import importlib
import sys
from unittest.mock import MagicMock

for name in ("xbmc", "xbmcgui", "xbmcplugin", "xbmcaddon", "xbmcvfs", "inputstreamhelper"):
    sys.modules[name] = MagicMock()

importlib.import_module(sys.argv[1])
"""


@pytest.fixture
def item():
    """ListItem as on Kodi 19: its video info tag has no setters."""
    list_item = MagicMock()
    list_item.getVideoInfoTag.return_value = MagicMock(spec=[])
    return list_item


def test_sets_video_info_without_resume(item):
    apply_video_info(item, {"title": "T"})

    item.setInfo.assert_called_once_with("video", {"title": "T"})
    item.setProperty.assert_not_called()


def test_sets_total_and_resume_time(item):
    apply_video_info(item, {"title": "T"}, resume=(600, 1200))

    assert item.setProperty.call_args_list == [call("TotalTime", "1200.0"), call("ResumeTime", "600.0")]


def test_position_zero_sets_total_time_only(item):
    apply_video_info(item, {"title": "T"}, resume=(0, 1200))

    assert item.setProperty.call_args_list == [call("TotalTime", "1200.0")]


@pytest.mark.parametrize(
    "module_name",
    [
        "resources.lib.kodi_compat",
        "resources.lib.utils",
        "resources.lib.presentation",
    ],
)
def test_import_order(module_name):
    result = subprocess.run(
        [sys.executable, "-c", IMPORT_AS_FIRST_MODULE, module_name],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


TAG_SETTERS = [
    "setTitle",
    "setTvShowTitle",
    "setSeason",
    "setEpisode",
    "setPlot",
    "setPlotOutline",
    "setPlaycount",
    "setDuration",
    "setYear",
    "setFirstAired",
    "setPremiered",
    "setRating",
    "setMediaType",
    "setGenres",
    "setResumePoint",
]


@pytest.fixture
def tag_item():
    """ListItem as on Kodi 20+: its video info tag has setters."""
    list_item = MagicMock()
    list_item.getVideoInfoTag.return_value = MagicMock(spec_set=TAG_SETTERS)
    return list_item


def typed(value):
    """Pair a value with its exact type, because Kodi rejects 2.0 where it expects 2."""
    if isinstance(value, list):
        return list, [typed(element) for element in value]
    return type(value), value


def tag_calls(list_item):
    """All calls on the video info tag as (setter, typed positional arguments), sorted by setter name."""
    calls = []
    for name, args, kwargs in list_item.getVideoInfoTag.return_value.method_calls:
        assert kwargs == {}, name
        calls.append((name, [typed(arg) for arg in args]))
    return sorted(calls, key=lambda entry: entry[0])


def expected_calls(*calls):
    return sorted(((name, [typed(arg) for arg in args]) for name, *args in calls), key=lambda entry: entry[0])


def test_setters(tag_item):
    info = {
        "title": "T",
        "tvshowtitle": "Show",
        "season": "2",
        "episode": 5,
        "plot": None,
        "plotoutline": "O",
        "playcount": 0,
        "duration": 1440,
        "year": "2016-01-01",
        "aired": "2016-01-01",
        "premiered": "2016",
        "rating": 0,
        "mediatype": "episode",
        "genre": "anime",
    }

    apply_video_info(tag_item, info)

    assert tag_calls(tag_item) == expected_calls(
        ("setTitle", "T"),
        ("setTvShowTitle", "Show"),
        ("setSeason", 2),
        ("setEpisode", 5),
        ("setPlot", ""),
        ("setPlotOutline", "O"),
        ("setPlaycount", 0),
        ("setDuration", 1440),
        ("setYear", 2016),
        ("setFirstAired", "2016-01-01"),
        ("setPremiered", "2016"),
        ("setRating", 0.0),
        ("setMediaType", "episode"),
        ("setGenres", ["anime"]),
    )
    tag_item.setInfo.assert_not_called()
    tag_item.setProperty.assert_not_called()


def test_only_given_keys(tag_item):
    apply_video_info(tag_item, {"title": "T"})

    assert tag_calls(tag_item) == expected_calls(("setTitle", "T"))
    tag_item.setInfo.assert_not_called()


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, 0),
        ("", 0),
        ("SP", 0),
        ("12", 12),
        ("-1", -1),
        (23.5, 23),
    ],
)
def test_integer_conversion(tag_item, value, expected):
    apply_video_info(tag_item, {"season": value})

    assert tag_calls(tag_item) == expected_calls(("setSeason", expected))


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, 0.0),
        ("4.5", 4.5),
        ("x", 0.0),
    ],
)
def test_rating_conversion(tag_item, value, expected):
    apply_video_info(tag_item, {"rating": value})

    assert tag_calls(tag_item) == expected_calls(("setRating", expected))


def test_unknown_keys_use_set_info(tag_item):
    apply_video_info(tag_item, {"title": "T", "studio": "S"})

    assert tag_calls(tag_item) == expected_calls(("setTitle", "T"))
    tag_item.setInfo.assert_called_once_with("video", {"studio": "S"})


@pytest.mark.parametrize(
    "resume, expected",
    [
        ((600, 1200), [("setResumePoint", 600.0, 1200.0)]),
        ((0, 1200), [("setResumePoint", 0.0, 1200.0)]),
        (None, []),
    ],
)
def test_resume_point(tag_item, resume, expected):
    apply_video_info(tag_item, {"title": "T"}, resume=resume)

    assert tag_calls(tag_item) == expected_calls(("setTitle", "T"), *expected)
    tag_item.setProperty.assert_not_called()
