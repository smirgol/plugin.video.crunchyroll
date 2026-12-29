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

from ..models import ListableItem


def format_long_episode_title(
    season_title: str | None, series_number: int | None, episode_number: int | None, title: str
) -> str:
    episode_part = format_season_episode_title(series_number, episode_number, title)

    return " - ".join(part for part in (season_title, episode_part) if part)


def format_season_episode_title(season: int | None, episode: int | None, title: str) -> str:
    code = ""
    if season is not None:
        code += "S" + f"{season:0>2}"
    if episode is not None:
        code += "E" + f"{episode:0>2}"

    return " - ".join(part for part in (code, title) if part)


def format_short_episode_title(episode_number: int, title: str) -> str:
    return " - ".join(part for part in (two_digits(episode_number), title) if part)


def two_digits(n: int) -> str:
    if not n:
        return "00"
    if n < 10:
        return "0" + str(n)
    return str(n)


def _is_watched(listable: ListableItem) -> bool:
    return getattr(listable, "playcount", None) == 1


def unwatched_first(listables: list[ListableItem]) -> list[ListableItem]:
    """Move all not yet watched entries to the top, keeping the given order inside both groups"""

    return sorted(listables, key=_is_watched)


def only_unwatched(listables: list[ListableItem]) -> list[ListableItem]:
    """Drop all watched entries, keeping the given order"""

    return [listable for listable in listables if not _is_watched(listable)]
