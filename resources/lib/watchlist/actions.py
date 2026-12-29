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

"""What the user can do with the watchlist: remove a series, back it up and restore it."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

import xbmc
import xbmcgui

from ..models.exceptions import CrunchyrollError
from ..utils.logging import log_error_with_trace
from .backup import WatchlistBackup, list_backups, write_backup
from .entries import WatchlistEntry, load_watchlist

if TYPE_CHECKING:
    from ..context import PluginContext

# seconds between two additions, so they do not look like a burst to the API
MIN_PAUSE = 4.0
MAX_PAUSE = 7.0
MAX_ERRORS_IN_A_ROW = 3


def remove_from_queue(ctx: PluginContext) -> bool:
    """Remove the series of the URL, after a backup of the whole watchlist. True if only this entry is gone."""
    content_id = ctx.args.get_arg("content_id")
    if not content_id:
        _notify(ctx, 30606)
        return False

    try:
        entries = load_watchlist(ctx)
    except Exception:
        _log(ctx, "Failed to load the watchlist")
        _notify(ctx, 30607)
        return False

    chosen = next((entry for entry in entries if entry.content_id == content_id), None)
    if chosen is None:
        _notify(ctx, 30606)
        _refresh()
        return False

    if not xbmcgui.Dialog().yesno(ctx.args.addon_name, _text(ctx, 30604) % chosen.title):
        return False

    # without a verified backup nothing may be removed
    try:
        write_backup(ctx, entries, automatic=True)
    except Exception:
        _log(ctx, "Failed to back up the watchlist")
        _notify(ctx, 30607)
        return False

    return _remove_and_check(ctx, entries, chosen)


def backup_watchlist(ctx: PluginContext) -> bool:
    """Write the whole watchlist to a new backup file."""
    try:
        entries = load_watchlist(ctx)
        filename = write_backup(ctx, entries, automatic=False)
    except Exception:
        _log(ctx, "Failed to back up the watchlist")
        _notify(ctx, 30609)
        return False

    _show(ctx, _text(ctx, 30608) % (len(entries), filename))
    return True


def restore_watchlist(ctx: PluginContext) -> bool:
    """Add the entries of a backup which are missing from the watchlist. Nothing is ever removed."""
    try:
        backups = list_backups(ctx)
    except Exception:
        _log(ctx, "Failed to read the watchlist backups")
        _notify(ctx, 30619)
        return False
    if not backups:
        _show(ctx, _text(ctx, 30610))
        return False

    choice = xbmcgui.Dialog().select(_text(ctx, 30602), [_label(ctx, backup) for backup in backups])
    if choice < 0:
        return False

    try:
        present = {entry.content_id for entry in load_watchlist(ctx)}
    except Exception:
        _log(ctx, "Failed to load the watchlist")
        _notify(ctx, 30616)
        return False

    missing = [entry for entry in backups[choice].entries if entry.content_id not in present]
    if not missing:
        _show(ctx, _text(ctx, 30613))
        return True
    if not xbmcgui.Dialog().yesno(ctx.args.addon_name, _text(ctx, 30614) % len(missing)):
        return False

    restored = _add_entries(ctx, missing)
    # no dialog while Kodi is shutting down
    if not ctx.monitor.abortRequested():
        _show(ctx, _text(ctx, 30618) % (restored, len(missing)))
    return restored == len(missing)


def _remove_and_check(ctx: PluginContext, before: list[WatchlistEntry], chosen: WatchlistEntry) -> bool:
    try:
        ctx.api.remove_from_watchlist(chosen.content_id)
        accepted = True
    except Exception:
        _log(ctx, "Failed to remove from the watchlist")
        accepted = False

    # also after an error: the request may have arrived, and more than the chosen entry may be gone
    try:
        remaining = {entry.content_id for entry in load_watchlist(ctx)}
    except Exception:
        _log(ctx, "Failed to check the watchlist after the removal")
        # nobody knows the state of the list now, so neither success nor failure may be claimed
        _show(ctx, _text(ctx, 30620))
        _refresh()
        return False

    lost = [entry for entry in before if entry != chosen and entry.content_id not in remaining]
    if lost:
        _show(ctx, _text(ctx, 30617) % len(lost))

    removed = accepted and chosen.content_id not in remaining
    _notify(ctx, 30605 if removed else 30606, xbmcgui.NOTIFICATION_INFO if removed else xbmcgui.NOTIFICATION_ERROR)
    _refresh()
    return removed and not lost


def _add_entries(ctx: PluginContext, entries: list[WatchlistEntry]) -> int:
    """Add the entries one by one until done, cancelled or failing, and return how many are back."""
    restored = errors_in_a_row = 0
    dialog = xbmcgui.DialogProgress()
    dialog.create(ctx.args.addon_name)
    try:
        # the list shows the latest addition first, so the top entry is added last
        for number, entry in enumerate(reversed(entries), start=1):
            if number > 1 and not _pause(ctx, dialog):
                break
            if ctx.monitor.abortRequested() or dialog.iscanceled():
                break
            dialog.update((number - 1) * 100 // len(entries), _text(ctx, 30615) % (number, len(entries)))
            try:
                # True and False both mean that the entry is on the list now
                ctx.api.add_to_watchlist(entry.content_id, ctx.args.subtitle)
            except CrunchyrollError:
                _log(ctx, f"Failed to restore {entry.content_id}")
                errors_in_a_row += 1
                if errors_in_a_row == MAX_ERRORS_IN_A_ROW:
                    if not _go_on(ctx, is_last=number == len(entries)):
                        break
                    errors_in_a_row = 0
            else:
                restored += 1
                errors_in_a_row = 0
    except Exception:
        _log(ctx, "Restoring the watchlist stopped")
    finally:
        dialog.close()
    return restored


def _go_on(ctx: PluginContext, is_last: bool) -> bool:
    """Ask after several errors whether to try the next entries. No question if there is nothing to go on with."""
    if is_last or ctx.monitor.abortRequested():
        return False
    return xbmcgui.Dialog().yesno(ctx.args.addon_name, _text(ctx, 30621))


def _pause(ctx: PluginContext, dialog: xbmcgui.DialogProgress) -> bool:
    """Wait in small steps, so that cancelling takes effect quickly. False if Kodi is shutting down."""
    remaining = random.uniform(MIN_PAUSE, MAX_PAUSE)
    while remaining > 0 and not dialog.iscanceled():
        step = min(1.0, remaining)
        if ctx.monitor.waitForAbort(step):
            return False
        remaining -= step
    return True


def _label(ctx: PluginContext, backup: WatchlistBackup) -> str:
    label = f"{backup.created} - {_text(ctx, 30611) % len(backup.entries)}"
    return f"{label} ({_text(ctx, 30612)})" if backup.automatic else label


def _text(ctx: PluginContext, string_id: int) -> str:
    return ctx.args.addon.getLocalizedString(string_id)


def _show(ctx: PluginContext, message: str) -> None:
    xbmcgui.Dialog().ok(ctx.args.addon_name, message)


def _notify(ctx: PluginContext, string_id: int, icon: str = xbmcgui.NOTIFICATION_ERROR) -> None:
    xbmcgui.Dialog().notification(ctx.args.addon_name, _text(ctx, string_id), icon)


def _log(ctx: PluginContext, message: str) -> None:
    """Log the current exception. The caller tells the user, so there is no second notification."""
    log_error_with_trace(message, show_notification=False, addon=ctx.args.addon)


def _refresh() -> None:
    xbmc.executebuiltin("Container.Refresh")
