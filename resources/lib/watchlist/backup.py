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

"""Backup files of the watchlist in the addon data folder."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import xbmc
import xbmcvfs

from ..http_utils import is_content_id
from ..utils.logging import crunchy_log
from .entries import WatchlistEntry

if TYPE_CHECKING:
    from ..context import PluginContext

KEEP_AUTOMATIC = 10
FORMAT_VERSION = 1
FOLDER_NAME = "watchlist_backups/"
MANUAL_PREFIX = "watchlist_"
AUTOMATIC_PREFIX = "watchlist_auto_"
# exactly the names written here, so that a file the user renamed is never taken for one of them
AUTOMATIC_FILENAME = re.compile(AUTOMATIC_PREFIX + r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}(_[0-9]+)?\.json")


@dataclass(frozen=True)
class WatchlistBackup:
    filename: str
    created: str
    automatic: bool
    profile_id: str
    entries: list[WatchlistEntry]


class BackupError(Exception):
    """No verified backup could be written."""


def write_backup(
    ctx: PluginContext, entries: list[WatchlistEntry], automatic: bool, now: datetime | None = None
) -> str:
    """Write the entries to a new file, verify it and return its name.

    Raises:
        BackupError: If there is no complete backup on disk afterwards
    """
    profile = ctx.api.profile_data
    if not profile.profile_id:
        raise BackupError("No profile id")

    now = now or datetime.now()
    content = {
        "version": FORMAT_VERSION,
        "created": now.strftime("%Y-%m-%d %H:%M:%S"),
        "automatic": automatic,
        "profile_id": profile.profile_id,
        "profile_name": profile.profile_name,
        "entries": [{"id": entry.content_id, "title": entry.title} for entry in entries],
    }
    prefix = AUTOMATIC_PREFIX if automatic else MANUAL_PREFIX
    try:
        folder = _backup_folder(ctx)
        if not xbmcvfs.exists(folder) and not xbmcvfs.mkdirs(folder):
            raise BackupError(f"Cannot create folder {folder}")
        filename = _unused_filename(folder, prefix + now.strftime("%Y-%m-%d_%H%M%S"))
        _write_verified(folder, filename, content, entries)
    except BackupError:
        raise
    except Exception as e:
        raise BackupError(f"Cannot write backup: {e}") from e

    if automatic:
        _prune(ctx, keep=filename)
    return filename


def list_backups(ctx: PluginContext) -> list[WatchlistBackup]:
    """Return the readable backups of the current profile, newest first."""
    folder = _backup_folder(ctx)
    if not xbmcvfs.exists(folder):
        return []

    backups = []
    for filename in xbmcvfs.listdir(folder)[1]:
        try:
            backup = _read_backup(folder, filename)
        except Exception as e:
            crunchy_log(f"Skipping unusable backup file {filename}: {e}", xbmc.LOGWARNING)
            continue
        if backup.profile_id == ctx.api.profile_data.profile_id:
            backups.append(backup)
    return sorted(backups, key=lambda backup: (backup.created, backup.filename), reverse=True)


def _backup_folder(ctx: PluginContext) -> str:
    return xbmcvfs.translatePath(ctx.args.addon.getAddonInfo("profile")) + FOLDER_NAME


def _unused_filename(folder: str, stem: str) -> str:
    filename = f"{stem}.json"
    number = 1
    while xbmcvfs.exists(folder + filename):
        number += 1
        filename = f"{stem}_{number}.json"
    return filename


def _write_verified(folder: str, filename: str, content: dict, entries: list[WatchlistEntry]) -> None:
    try:
        with xbmcvfs.File(folder + filename, "w") as file:
            if not file.write(json.dumps(content, indent=2, ensure_ascii=False)):
                raise BackupError(f"Writing {filename} failed")
        expected = WatchlistBackup(
            filename, content["created"], content["automatic"], content["profile_id"], list(entries)
        )
        if _read_backup(folder, filename) != expected:
            raise BackupError(f"{filename} differs from what was written")
    except Exception:
        _delete(folder + filename)
        raise


def _read_backup(folder: str, filename: str) -> WatchlistBackup:
    with xbmcvfs.File(folder + filename) as file:
        data = json.loads(file.read())

    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != FORMAT_VERSION:
        raise ValueError("Not a backup of a known version")
    created, automatic = data.get("created"), data.get("automatic")
    profile_id, items = data.get("profile_id"), data.get("entries")
    if not (isinstance(created, str) and isinstance(automatic, bool)):
        raise ValueError("Invalid creation time or kind")
    if not (isinstance(profile_id, str) and profile_id and isinstance(items, list)):
        raise ValueError("Invalid profile id or entries")
    return WatchlistBackup(filename, created, automatic, profile_id, [_read_entry(item) for item in items])


def _read_entry(item: object) -> WatchlistEntry:
    if not (isinstance(item, dict) and is_content_id(item.get("id")) and isinstance(item.get("title"), str)):
        raise ValueError("Invalid entry")
    return WatchlistEntry(item["id"], item["title"])


def _prune(ctx: PluginContext, keep: str) -> None:
    """Delete the oldest automatic backups. Files the user renamed are left alone."""
    try:
        older = [
            backup.filename
            for backup in list_backups(ctx)
            if backup.automatic and AUTOMATIC_FILENAME.fullmatch(backup.filename) and backup.filename != keep
        ]
        # the file just written takes one of the places, even if the clock makes it look old
        for filename in older[KEEP_AUTOMATIC - 1 :]:
            _delete(_backup_folder(ctx) + filename)
    except Exception as e:
        crunchy_log(f"Removing old backups failed: {e}", xbmc.LOGWARNING)


def _delete(path: str) -> None:
    """Best effort: a file that stays behind is only logged."""
    try:
        if not xbmcvfs.delete(path):
            crunchy_log(f"Could not delete {path}", xbmc.LOGWARNING)
    except Exception as e:
        crunchy_log(f"Could not delete {path}: {e}", xbmc.LOGWARNING)
