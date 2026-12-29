"""
Unit tests for the backup files of the watchlist.

The functions run against a fake of Kodi's file system that works on a temporary folder, so the tests see the real
files. A backup that is reported as written has to be complete, and no file of the user may get lost.
"""

import json
import re
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from resources.lib.context import PluginContext
from resources.lib.models.account import ProfileData
from tests.fixtures.fake_vfs import FakeVfs

PROFILE_URL = "special://profile/addon_data/plugin.video.crunchyroll/"
PROFILE_ID = "profile-1"
OTHER_PROFILE_ID = "profile-2"
NOW = datetime(2026, 12, 29, 20, 15, 0)
CREATED = "2026-12-29 20:15:00"
MANUAL_NAME = "watchlist_2026-12-29_201500.json"
AUTOMATIC_NAME = "watchlist_auto_2026-12-29_201500.json"
TITLES = {"GR9P57W96": "Saga of Tanya the Evil", "GRMOVIE": 'Größe "XL" \\ été', "GRVN8VK8R": "鬼滅の刃"}


# The modules are imported inside the helpers, so that a missing module fails the single tests and not the collection.
def _backup_module():
    from resources.lib.watchlist import backup

    return backup


def _entries(titles=None):
    from resources.lib.watchlist.entries import WatchlistEntry

    return [WatchlistEntry(content_id=key, title=title) for key, title in (titles or TITLES).items()]


def _write(ctx, automatic=False, now=NOW, titles=None):
    return _backup_module().write_backup(ctx, _entries(titles), automatic=automatic, now=now)


def _assert_write_fails(ctx, automatic=False):
    backup = _backup_module()
    with pytest.raises(backup.BackupError):
        backup.write_backup(ctx, _entries(), automatic=automatic, now=NOW)


def _list(ctx):
    return _backup_module().list_backups(ctx)


@pytest.fixture
def vfs(tmp_path, monkeypatch):
    fake = FakeVfs(tmp_path)
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def log(monkeypatch):
    mock = Mock()
    monkeypatch.setattr(sys.modules["xbmc"], "log", mock)
    return mock


def _make_ctx(profile_id=PROFILE_ID, profile_name="Marta"):
    """The api offers the profile only: a backup must not need any request."""
    addon = SimpleNamespace(getAddonInfo={"profile": PROFILE_URL, "name": "Crunchyroll"}.get)
    profile_data = ProfileData({"profile_id": profile_id, "profile_name": profile_name})
    return PluginContext(
        api=SimpleNamespace(profile_data=profile_data),
        args=SimpleNamespace(addon=addon, addon_name="Crunchyroll"),
        monitor=MagicMock(),
    )


@pytest.fixture
def ctx(vfs):
    return _make_ctx()


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "addon_data" / "plugin.video.crunchyroll" / "watchlist_backups"


def _content(**changes):
    content = {
        "version": 1,
        "created": "2026-12-01 08:00:00",
        "automatic": True,
        "profile_id": PROFILE_ID,
        "profile_name": "Marta",
        "entries": [{"id": "GR1", "title": "A series"}],
    }
    content.update(changes)
    return content


def _put(folder, name, content):
    """Place a file in the backup folder without the code under test."""
    folder.mkdir(parents=True, exist_ok=True)
    assert not (folder / name).exists(), "two test files with the same name"
    raw = content if isinstance(content, bytes) else json.dumps(content).encode("utf-8")
    (folder / name).write_bytes(raw)
    return name


def _put_backups(folder, count, automatic=True, profile_id=PROFILE_ID, newest=NOW - timedelta(days=1)):
    """Place backups, one per day. Returns the names, newest first."""
    names = []
    for age in range(count):
        created = newest - timedelta(days=age)
        prefix = "watchlist_auto_" if automatic else "watchlist_"
        names.append(
            _put(
                folder,
                f"{prefix}{created:%Y-%m-%d_%H%M%S}.json",
                _content(created=f"{created:%Y-%m-%d %H:%M:%S}", automatic=automatic, profile_id=profile_id),
            )
        )
    return names


def _snapshot(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()} if folder.is_dir() else {}


def _without(*keys):
    return {key: value for key, value in _content().items() if key not in keys}


class TestWriteBackup:
    @pytest.mark.parametrize(("automatic", "name"), [(False, MANUAL_NAME), (True, AUTOMATIC_NAME)])
    def test_writes_all_entries_and_nothing_else(self, ctx, folder, automatic, name):
        assert _write(ctx, automatic) == name

        assert [path.name for path in folder.iterdir()] == [name]
        assert json.loads((folder / name).read_text(encoding="utf-8")) == {
            "version": 1,
            "created": CREATED,
            "automatic": automatic,
            "profile_id": PROFILE_ID,
            "profile_name": "Marta",
            "entries": [{"id": key, "title": title} for key, title in TITLES.items()],
        }

    def test_titles_stay_readable_in_the_file(self, ctx, folder):
        name = _write(ctx)

        text = (folder / name).read_text(encoding="utf-8")
        assert "鬼滅の刃" in text
        assert "Größe" in text

    def test_uses_the_current_time_by_default(self, ctx, folder):
        name = _backup_module().write_backup(ctx, _entries(), automatic=False)

        match = re.fullmatch(r"watchlist_(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})\.json", name)
        assert match
        date, hours, minutes, seconds = match.groups()
        created = json.loads((folder / name).read_text(encoding="utf-8"))["created"]
        assert created == f"{date} {hours}:{minutes}:{seconds}"

    @pytest.mark.parametrize(("automatic", "name"), [(False, MANUAL_NAME), (True, AUTOMATIC_NAME)])
    def test_same_second_gets_a_new_name_and_overwrites_nothing(self, ctx, folder, automatic, name):
        names = [_write(ctx, automatic, titles={f"GR{number}": "A series"}) for number in range(3)]

        stem = name[: -len(".json")]
        assert names == [name, f"{stem}_2.json", f"{stem}_3.json"]
        written = [json.loads((folder / name).read_text(encoding="utf-8")) for name in names]
        assert [[entry["id"] for entry in content["entries"]] for content in written] == [["GR0"], ["GR1"], ["GR2"]]

    def test_existing_unreadable_file_is_not_overwritten(self, ctx, folder):
        _put(folder, MANUAL_NAME, b"damaged")

        assert _write(ctx) != MANUAL_NAME

        assert (folder / MANUAL_NAME).read_bytes() == b"damaged"


def _change_entries(change):
    """Damage that keeps the file valid JSON: only a comparison of the entries finds it."""

    def damage(raw):
        content = json.loads(raw.decode("utf-8"))
        change(content["entries"])
        return json.dumps(content).encode("utf-8")

    return damage


def _change_content(**changes):
    """Damage outside the entries. A change is a function of the written value."""

    def damage(raw):
        content = json.loads(raw.decode("utf-8"))
        for key, change in changes.items():
            content[key] = change(content[key])
        return json.dumps(content).encode("utf-8")

    return damage


def _unreadable_new_file(vfs):
    vfs.read_error = OSError("read failed")
    vfs.unreadable = {MANUAL_NAME, AUTOMATIC_NAME}


def _set(**attributes):
    def apply(vfs):
        for name, value in attributes.items():
            setattr(vfs, name, value)

    return apply


def _first_half(raw):
    return raw[: len(raw) // 2]


WRITE_FAULTS = [
    pytest.param(_set(write_result=False), id="write-returns-false"),
    pytest.param(_set(write_result=False, damage=_first_half), id="disk-full"),
    pytest.param(_set(write_error=OSError("write failed")), id="write-raises"),
    pytest.param(_set(damage=_first_half), id="file-truncated"),
    pytest.param(_set(damage=lambda raw: b""), id="file-empty"),
    pytest.param(_set(damage=_change_entries(lambda entries: entries.pop())), id="entry-missing"),
    pytest.param(_set(damage=_change_entries(lambda entries: entries[0].update(id="GROTHER"))), id="other-id"),
    pytest.param(_set(damage=_change_entries(lambda entries: entries[0].update(title="Other"))), id="other-title"),
    pytest.param(_unreadable_new_file, id="read-back-raises"),
    pytest.param(_set(damage=_change_content(created=lambda value: "2000-01-01 00:00:00")), id="other-created"),
    pytest.param(_set(damage=_change_content(automatic=lambda value: not value)), id="other-kind"),
    pytest.param(_set(damage=_change_content(profile_id=lambda value: OTHER_PROFILE_ID)), id="other-profile"),
]


class TestWriteFailure:
    @pytest.mark.parametrize("automatic", [False, True], ids=["manual", "automatic"])
    @pytest.mark.parametrize("break_vfs", WRITE_FAULTS)
    def test_raises_and_changes_no_other_file(self, ctx, vfs, folder, break_vfs, automatic):
        _put_backups(folder, 12)
        before = _snapshot(folder)
        break_vfs(vfs)

        _assert_write_fails(ctx, automatic)

        assert _snapshot(folder) == before

    @pytest.mark.parametrize(
        "break_delete", [_set(can_delete=False), _set(delete_error=OSError("delete failed"))], ids=["false", "raises"]
    )
    def test_broken_file_that_cannot_be_deleted_is_still_a_backup_error(self, ctx, vfs, break_delete):
        vfs.damage = _first_half
        break_delete(vfs)

        _assert_write_fails(ctx)

    @pytest.mark.parametrize(
        "break_vfs",
        [_set(can_create_folders=False), _set(mkdirs_error=OSError("read-only"))],
        ids=["returns-false", "raises"],
    )
    def test_folder_cannot_be_created(self, ctx, vfs, break_vfs):
        break_vfs(vfs)

        _assert_write_fails(ctx)

    @pytest.mark.parametrize("profile_id", [None, ""])
    def test_no_profile_id(self, vfs, folder, profile_id):
        _assert_write_fails(_make_ctx(profile_id=profile_id))

        assert _snapshot(folder) == {}


DAMAGED_FILES = [
    pytest.param(b"", id="empty"),
    pytest.param(b"not json", id="no-json"),
    pytest.param(json.dumps(_content()).encode("utf-8")[:-20], id="truncated"),
    pytest.param(b"\xff\xfe\x00\x81", id="binary"),
    pytest.param(b"null", id="json-null"),
    pytest.param(b"[]", id="json-list"),
    pytest.param(b'"text"', id="json-text"),
    pytest.param(b"123", id="json-number"),
    pytest.param({"some": "other addon"}, id="foreign"),
    pytest.param(_without("version"), id="no-version"),
    pytest.param(_content(version=2), id="unknown-version"),
    pytest.param(_without("created"), id="no-created"),
    pytest.param(_content(created=20261201), id="created-number"),
    pytest.param(_without("automatic"), id="no-automatic"),
    pytest.param(_content(automatic="false"), id="automatic-text"),
    pytest.param(_without("profile_id"), id="no-profile-id"),
    pytest.param(_without("entries"), id="no-entries"),
    pytest.param(_content(entries=None), id="entries-none"),
    pytest.param(_content(entries={"id": "GR1", "title": "A series"}), id="entries-not-a-list"),
    pytest.param(_content(entries=["GR1"]), id="entry-not-an-object"),
    pytest.param(_content(entries=[{"title": "A series"}]), id="entry-without-id"),
    *[
        pytest.param(
            _content(entries=[{"id": "GR1", "title": "A series"}, {"id": content_id, "title": "A series"}]),
            id=f"entry-id-{content_id!r}",
        )
        for content_id in (None, "", " ", "gr1", "../X", "GR1/", "GR1\n", 123)
    ],
]


class TestListBackups:
    def test_missing_folder(self, ctx):
        assert _list(ctx) == []

    @pytest.mark.parametrize(("automatic", "name"), [(False, MANUAL_NAME), (True, AUTOMATIC_NAME)])
    def test_gives_back_what_was_written(self, ctx, automatic, name):
        _write(ctx, automatic)

        assert _list(ctx) == [
            _backup_module().WatchlistBackup(
                filename=name, created=CREATED, automatic=automatic, profile_id=PROFILE_ID, entries=_entries()
            )
        ]

    def test_newest_first_whether_manual_or_automatic(self, ctx):
        for days, automatic in ((2, False), (0, False), (3, True), (1, True)):
            _write(ctx, automatic, now=NOW - timedelta(days=days))

        assert [(backup.created, backup.automatic) for backup in _list(ctx)] == [
            ("2026-12-29 20:15:00", False),
            ("2026-12-28 20:15:00", True),
            ("2026-12-27 20:15:00", False),
            ("2026-12-26 20:15:00", True),
        ]

    def test_only_backups_of_the_current_profile(self, ctx, folder):
        own = _put_backups(folder, 2)
        _put_backups(folder, 2, profile_id=OTHER_PROFILE_ID, newest=NOW + timedelta(days=5))

        assert [backup.filename for backup in _list(ctx)] == own

    @pytest.mark.parametrize("content", DAMAGED_FILES)
    def test_damaged_file_is_skipped_logged_and_kept(self, ctx, vfs, folder, log, content):
        _put(folder, "watchlist_auto_2026-12-28_120000.json", content)
        good = _put(folder, "watchlist_2026-12-27_120000.json", _content(automatic=False))
        before = _snapshot(folder)
        log.reset_mock()

        assert [backup.filename for backup in _list(ctx)] == [good]

        assert log.called
        assert vfs.deleted == []
        assert _snapshot(folder) == before

    def test_unreadable_file_is_skipped_logged_and_kept(self, ctx, vfs, folder, log):
        newest, good = _put_backups(folder, 2)
        vfs.read_error = OSError("read failed")
        vfs.unreadable = {newest}
        log.reset_mock()

        assert [backup.filename for backup in _list(ctx)] == [good]

        assert log.called
        assert vfs.deleted == []

    def test_other_files_and_folders_do_not_matter(self, ctx, folder):
        _put(folder, "notes.txt", b"my notes")
        (folder / "old").mkdir()
        good = _put_backups(folder, 1)

        assert [backup.filename for backup in _list(ctx)] == good


class TestPruning:
    @pytest.mark.parametrize("existing", [8, 9, 10, 13])
    def test_newest_ten_automatic_backups_stay(self, ctx, folder, existing):
        names = _put_backups(folder, existing)

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, *names[:9]}

    def test_manual_backup_deletes_nothing(self, ctx, folder):
        names = _put_backups(folder, 13)

        new = _write(ctx, automatic=False)

        assert set(_snapshot(folder)) == {new, *names}

    def test_manual_backups_and_other_profiles_are_neither_deleted_nor_counted(self, ctx, folder):
        own = _put_backups(folder, 9)
        manual = _put_backups(folder, 13, automatic=False, newest=NOW - timedelta(days=100))
        other = _put_backups(folder, 13, profile_id=OTHER_PROFILE_ID, newest=NOW - timedelta(days=200))

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, *own, *manual, *other}

    @pytest.mark.parametrize("age", [timedelta(hours=1), timedelta(days=100)], ids=["newer", "older"])
    def test_renamed_automatic_backups_are_neither_deleted_nor_counted(self, ctx, folder, age):
        names = _put_backups(folder, 9)
        created = f"{NOW - age:%Y-%m-%d %H:%M:%S}"
        renamed = [
            _put(folder, name, _content(created=created))
            for name in (
                "before_cleanup.json",
                "watchlist_2026-12-01_080000.json",
                "copy_of_watchlist_auto_2026-12-01_080000.json",
                "watchlist_auto_2026-12-01_080000_before_cleanup.json",
                "watchlist_auto_2026-12-01_080000 (1).json",
                "watchlist_auto_2026-12-01_080000_2_keep.json",
                "watchlist_auto_2026-12-01.json",
            )
        ]

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, *names, *renamed}

    def test_numbered_names_of_the_same_second_are_pruned_too(self, ctx, folder):
        names = _put_backups(folder, 9)
        for number in (2, 13):
            _put(folder, f"watchlist_auto_2020-01-01_000000_{number}.json", _content(created="2020-01-01 00:00:00"))

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, *names}

    @pytest.mark.parametrize("content", [*DAMAGED_FILES, pytest.param(_content(automatic=False), id="manual-content")])
    def test_file_that_is_no_automatic_backup_is_never_deleted(self, ctx, folder, content):
        protected = _put(folder, "watchlist_auto_2020-01-01_000000.json", content)
        names = _put_backups(folder, 10)

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, protected, *names[:9]}

    def test_unreadable_file_is_never_deleted(self, ctx, vfs, folder):
        names = _put_backups(folder, 13)
        vfs.read_error = OSError("read failed")
        vfs.unreadable = {names[-1]}

        new = _write(ctx, automatic=True)

        assert set(_snapshot(folder)) == {new, names[-1], *names[:9]}

    @pytest.mark.parametrize("newest", [NOW, NOW + timedelta(days=400)], ids=["same-second", "clock-set-back"])
    def test_new_backup_survives_even_if_it_is_not_the_newest(self, ctx, folder, newest):
        """The caller removes an entry right after this, so the returned file has to exist."""
        for number in range(12):
            _put(
                folder,
                f"watchlist_auto_{newest:%Y-%m-%d_%H%M%S}{f'_{number + 1}' if number else ''}.json",
                _content(created=f"{newest:%Y-%m-%d %H:%M:%S}"),
            )

        new = _write(ctx, automatic=True)

        written = json.loads((folder / new).read_text(encoding="utf-8"))
        assert [entry["id"] for entry in written["entries"]] == list(TITLES)

    @pytest.mark.parametrize(
        "break_vfs",
        [
            pytest.param(_set(can_delete=False), id="delete-returns-false"),
            pytest.param(_set(delete_error=OSError("delete failed")), id="delete-raises"),
            pytest.param(_set(listdir_error=OSError("listdir failed")), id="listdir-raises"),
        ],
    )
    def test_failure_while_pruning_is_logged_and_keeps_the_backup(self, ctx, vfs, folder, log, break_vfs):
        names = _put_backups(folder, 10)
        break_vfs(vfs)
        log.reset_mock()

        new = _write(ctx, automatic=True)

        assert log.called
        assert set(_snapshot(folder)) == {new, *names}
