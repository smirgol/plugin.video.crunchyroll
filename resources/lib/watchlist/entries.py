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

"""Loads the complete watchlist. An unclear answer is an error and never a shorter list."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..http_utils import is_content_id

if TYPE_CHECKING:
    from ..context import PluginContext

PAGE_SIZE = 1024


@dataclass(frozen=True)
class WatchlistEntry:
    content_id: str
    title: str


class IncompleteWatchlistError(Exception):
    """The watchlist could not be loaded completely."""


def load_watchlist(ctx: PluginContext) -> list[WatchlistEntry]:
    """Return all entries in the order the API delivers them.

    Raises:
        IncompleteWatchlistError: If the answers do not add up to a complete, unambiguous list
        LoginError: For authentication and network errors
        CrunchyrollError: For API errors
    """
    entries: list[WatchlistEntry] = []
    items, total = _load_page(ctx, 0)
    while True:
        entries.extend(_to_entry(item) for item in items)
        if len(entries) >= total:
            break
        if not items:
            raise IncompleteWatchlistError(f"Only {len(entries)} of {total} entries delivered")
        items, page_total = _load_page(ctx, len(entries))
        if page_total != total:
            raise IncompleteWatchlistError("The watchlist changed while loading")

    if len(entries) > total:
        raise IncompleteWatchlistError("More entries delivered than announced")
    if len({entry.content_id for entry in entries}) != len(entries):
        raise IncompleteWatchlistError("An entry was delivered twice")
    return entries


def _load_page(ctx: PluginContext, start: int) -> tuple[list, int]:
    response = ctx.api.make_request(
        method="GET",
        url=ctx.api.WATCHLIST_LIST_ENDPOINT.format(ctx.api.account_data.account_id),
        params={"n": PAGE_SIZE, "locale": ctx.args.subtitle, "start": start},
    )
    if not isinstance(response, dict) or "error" in response:
        raise IncompleteWatchlistError("No usable answer")
    items, total = response.get("items"), response.get("total")
    if not isinstance(items, list) or type(total) is not int:
        raise IncompleteWatchlistError("Answer without items or total")
    return items, total


def _dict_at(data: object, key: str) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _to_entry(item: object) -> WatchlistEntry:
    panel = _dict_at(item, "panel")
    if panel.get("type") == "episode":
        content_id, title = _series_of_episode(panel)
    else:
        content_id, title = _listing_of_panel(panel)

    if not is_content_id(content_id):
        raise IncompleteWatchlistError(f"Entry without usable id: {content_id!r}")
    return WatchlistEntry(content_id, title if isinstance(title, str) and title else content_id)


def _series_of_episode(panel: dict) -> tuple[object, object]:
    metadata = _dict_at(panel, "episode_metadata")
    series_id = metadata.get("series_id")
    if series_id is None:
        href = _dict_at(_dict_at(panel, "__links__"), "episode/series").get("href")
        series_id = href.rsplit("/", 1)[-1] if isinstance(href, str) else None
    return series_id, metadata.get("series_title") or panel.get("title")


def _listing_of_panel(panel: dict) -> tuple[object, object]:
    metadata = _dict_at(panel, "movie_metadata")
    listing_id = metadata.get("movie_listing_id")
    if listing_id is None:
        listing_id = panel.get("id")
    return listing_id, metadata.get("movie_listing_title") or panel.get("title")
