# Crunchyroll
# Copyright (C) 2023 smirgol
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from __future__ import annotations

import re
from typing import Callable

import xbmc
import xbmcgui

# strtol/strtod like: only a leading number counts
_LEADING_INTEGER = re.compile(r"\s*[+-]?\d+")
_LEADING_DECIMAL = re.compile(r"\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")


# Kodi's setters raise TypeError on wrong argument types, so the converters accept values of any type
def _text(value: object) -> str:
    return "" if value is None else str(value)


def _integer(value: object) -> int:
    # bool is an int subclass, but str(True) holds no number
    if isinstance(value, int):
        return int(value)
    match = _LEADING_INTEGER.match(_text(value))
    return int(match.group()) if match else 0


def _decimal(value: object) -> float:
    if isinstance(value, int):
        return float(value)
    match = _LEADING_DECIMAL.match(_text(value))
    return float(match.group()) if match else 0.0


def _text_list(value: object) -> list[str]:
    if value is None:
        return []
    values = value if isinstance(value, (list, tuple)) else [value]
    return [_text(element) for element in values]


# info key -> (InfoTagVideo setter, converter to the type the setter expects)
_SETTERS: dict[str, tuple[str, Callable[[object], object]]] = {
    "title": ("setTitle", _text),
    "tvshowtitle": ("setTvShowTitle", _text),
    "season": ("setSeason", _integer),
    "episode": ("setEpisode", _integer),
    "plot": ("setPlot", _text),
    "plotoutline": ("setPlotOutline", _text),
    "playcount": ("setPlaycount", _integer),
    "duration": ("setDuration", _integer),
    "year": ("setYear", _integer),
    "aired": ("setFirstAired", _text),
    "premiered": ("setPremiered", _text),
    "rating": ("setRating", _decimal),
    "mediatype": ("setMediaType", _text),
    "genre": ("setGenres", _text_list),
}


def apply_video_info(item: xbmcgui.ListItem, info: dict, resume: tuple[float, float] | None = None) -> None:
    """Pass video metadata and the resume position to a ListItem.

    resume is (position, total duration) in seconds. A position of 0 means no resume point.
    """
    tag = item.getVideoInfoTag()
    # Kodi 19 has the tag, but no setters
    if hasattr(tag, "setTitle"):
        _apply_with_setters(item, tag, info, resume)
    else:
        _apply_with_set_info(item, info, resume)


def _apply_with_setters(
    item: xbmcgui.ListItem, tag: xbmc.InfoTagVideo, info: dict, resume: tuple[float, float] | None
) -> None:
    if resume is not None:
        position, total = resume
        tag.setResumePoint(float(position), float(total))

    unknown = {}
    for key, value in info.items():
        if key in _SETTERS:
            setter, convert = _SETTERS[key]
            getattr(tag, setter)(convert(value))
        else:
            unknown[key] = value

    if unknown:
        item.setInfo("video", unknown)


def _apply_with_set_info(item: xbmcgui.ListItem, info: dict, resume: tuple[float, float] | None) -> None:
    if resume is not None:
        position, total = resume
        item.setProperty("TotalTime", str(float(total)))
        if position > 0:
            item.setProperty("ResumeTime", str(float(position)))

    item.setInfo("video", info)
