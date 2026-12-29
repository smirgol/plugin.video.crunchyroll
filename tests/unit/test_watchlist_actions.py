"""
Unit tests for the three watchlist actions of the user: remove a series, back up and restore.

A small fake server holds the watchlist; loading and backup files are the real modules on a temporary folder. Server,
dialogs, monitor and Kodi builtins write into one shared event list, so the order of the steps can be checked without
a clock. Each removal also records the backup files that exist at that moment.
ctx.args is not the shared mock: the actions get their own arguments.
"""

import json
import re
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
import xbmc
import xbmcgui

from resources.lib.api import API
from resources.lib.context import PluginContext
from resources.lib.models.account import AccountData, ProfileData
from resources.lib.models.exceptions import CrunchyrollError, LoginError
from resources.lib.utils.datetime import date_to_str, get_date
from tests.fixtures.fake_vfs import FakeVfs

ACCOUNT_ID = "account-1"
PROFILE_ID = "profile-1"
OTHER_PROFILE_ID = "profile-2"
PROFILE_URL = "special://profile/addon_data/plugin.video.crunchyroll/"
ADDON_NAME = "Crunchyroll"
NOW = datetime(2026, 12, 29, 20, 15, 0)

# more entries than the fake server delivers per page
SERIES = {"GRA": "Alpha", "GRB": "Beta", "GRC": '100% "Größe" %s', "GRD": "Delta", "GRE": "鬼滅の刃"}
PAGE_SIZE = 2
CHOSEN = "GRC"
OTHERS = ["GRA", "GRB", "GRD", "GRE"]

TEXTS = {
    30602: "restore queue",
    30604: "remove %s",
    30605: "removed",
    30606: "not removed",
    30607: "backup failed, nothing removed",
    30608: "%d saved to %s",
    30609: "backup failed",
    30610: "no backups",
    30611: "%d entries",
    30612: "automatic",
    30613: "nothing missing",
    30614: "add %d",
    30615: "entry %d of %d",
    30616: "queue not loaded",
    30617: "%d lost",
    30618: "%d of %d restored",
    30619: "backups not readable",
    30620: "not checked",
    30621: "go on?",
}


class World:
    """Event list plus the behaviour of the user and of Kodi. A cancel and a shutdown are irrevocable."""

    def __init__(self, folder):
        self.events = []
        self.confirms = True
        # answers to the question whether to go on after several errors, "yes" once they are used up
        self.go_on_answers = []
        self.selects = 0
        self.cancel_when = lambda: False
        self.abort_when = lambda: False
        self._cancelled = False
        self._aborted = False
        self._folder = folder

    def record(self, name, value=None):
        self.events.append((name, value))

    def values(self, name):
        return [value for event, value in self.events if event == name]

    def steps(self, *names):
        return [name for name, _ in self.events if name in names]

    def cancelled(self):
        self._cancelled = self._cancelled or self.cancel_when()
        return self._cancelled

    def aborted(self):
        self._aborted = self._aborted or self.abort_when()
        return self._aborted

    def files(self):
        return {path.name: path.read_bytes() for path in self._folder.iterdir()} if self._folder.is_dir() else {}

    def backups(self):
        """(automatic, ids) of every backup file on disk, read without the code under test"""
        contents = [json.loads(raw.decode("utf-8")) for raw in self.files().values()]
        return [(content["automatic"], [entry["id"] for entry in content["entries"]]) for content in contents]

    def put_file(self, name, raw):
        self._folder.mkdir(parents=True, exist_ok=True)
        (self._folder / name).write_bytes(raw)

    @property
    def removed_ids(self):
        return [content_id for content_id, _ in self.values("remove")]

    @property
    def added_ids(self):
        return [content_id for content_id, _ in self.values("add")]

    @property
    def questions_to_go_on(self):
        """the number of requests sent before each question whether to go on"""
        asked, sent = [], 0
        for name, value in self.events:
            if name == "add":
                sent += 1
            elif name == "yesno" and value[1] == TEXTS[30621]:
                asked.append(sent)
        return asked

    @property
    def waited(self):
        return sum(self.values("wait"))

    def waits_around_adds(self):
        """the waits before the first request, between each pair of requests, and after the last request"""
        groups = [[]]
        for name, value in self.events:
            if name == "add":
                groups.append([])
            elif name == "wait":
                groups[-1].append(value)
        return groups


class FakeApi:
    """The watchlist of one account. Endpoint and signatures are those of the real API client."""

    WATCHLIST_LIST_ENDPOINT = API.WATCHLIST_LIST_ENDPOINT

    def __init__(self, world):
        self.account_data = SimpleNamespace(account_id=ACCOUNT_ID, default_audio_language="ja-JP")
        self.profile_data = ProfileData({"profile_id": PROFILE_ID, "profile_name": "Marta"})
        self.series = dict(SERIES)
        self.load_faults = {}
        self.add_outcomes = {}
        # entries which can never be added
        self.refused = set()
        self.titles = dict(SERIES)
        self.remove_error = None
        self.on_remove = lambda content_id: self.series.pop(content_id, None)
        self._world = world

    def make_request(self, method, url, headers=None, params=None, data=None, json_data=None, is_retry=False):
        if method != "GET" or url != self.WATCHLIST_LIST_ENDPOINT.format(ACCOUNT_ID):
            self._refuse(method, url)
        start = params.get("start", 0)
        if start == 0:
            self._world.record("load")

        number = len(self._world.values("load"))
        if number in self.load_faults:
            fault = self.load_faults[number]
            if isinstance(fault, Exception):
                raise fault
            return fault
        page = list(self.series.items())[start : start + PAGE_SIZE]
        return {"total": len(self.series), "items": [_item(content_id, title) for content_id, title in page]}

    def remove_from_watchlist(self, content_id):
        self._world.record("remove", (content_id, self._world.backups()))
        self.on_remove(content_id)
        if self.remove_error:
            raise self.remove_error

    def add_to_watchlist(self, content_id, locale):
        self._world.record("add", (content_id, locale))
        outcome = self.add_outcomes.get(len(self._world.values("add")), True)
        if content_id in self.refused:
            outcome = CrunchyrollError("[404] not found")
        if isinstance(outcome, Exception):
            raise outcome
        # a new entry gets to the top of the list
        self.series = {content_id: self.titles[content_id], **self.series}
        return outcome

    def _refuse(self, *args, **kwargs):
        self._world.record("unexpected request", (args, kwargs))
        raise AssertionError("unexpected request")

    make_scraper_request = _refuse
    make_unauthenticated_request = _refuse


class FakeMonitor:
    def __init__(self, world):
        self._world = world

    def waitForAbort(self, timeout=-1):  # noqa: N802 - mirrors xbmc.Monitor
        self._world.record("wait", timeout)
        return self._world.aborted()

    def abortRequested(self):  # noqa: N802 - mirrors xbmc.Monitor
        return self._world.aborted()


class FakeProgress:
    def __init__(self, world):
        self._world = world

    def create(self, heading, message=""):
        self._world.record("progress open")
        self._world.record("progress message", message)

    def update(self, percent, message=""):
        self._world.record("progress percent", percent)
        if message:
            self._world.record("progress message", message)

    def iscanceled(self):
        return self._world.cancelled()

    def close(self):
        self._world.record("progress close")


class FakeDialog:
    def __init__(self, world):
        self._world = world

    def notification(self, heading, message, icon="", time=5000, sound=True):
        self._world.record("notification", message)
        self._world.record("notification icon", icon)

    def ok(self, heading, message):
        self._world.record("ok", (heading, message))
        return True

    def yesno(self, heading, message, nolabel="", yeslabel="", autoclose=0, defaultbutton=0):
        self._world.record("yesno", (heading, message))
        self._world.record("files at question", self._world.files())
        if message == TEXTS[30621]:
            return self._world.go_on_answers.pop(0) if self._world.go_on_answers else True
        return self._world.confirms

    def select(self, heading, list, autoclose=0, preselect=-1, useDetails=False):  # noqa: A002, N803 - mirrors Kodi
        self._world.record("select", (heading, list))
        return self._world.selects


def _item(content_id, title):
    return {
        "panel": {
            "type": "episode",
            "id": f"{content_id}EPISODE",
            "title": "Title of the episode",
            "episode_metadata": {"series_id": content_id, "series_title": title},
        }
    }


@pytest.fixture
def vfs(tmp_path, monkeypatch):
    fake = FakeVfs(tmp_path)
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def world(tmp_path, vfs, monkeypatch):
    world = World(tmp_path / "addon_data" / "plugin.video.crunchyroll" / "watchlist_backups")
    world.vfs = vfs
    world.api = FakeApi(world)
    world.url_args = {"mode": "remove_from_queue", "content_id": CHOSEN}

    monkeypatch.setattr(xbmcgui, "Dialog", lambda: FakeDialog(world))
    monkeypatch.setattr(xbmcgui, "DialogProgress", lambda: FakeProgress(world))
    monkeypatch.setattr(xbmc, "executebuiltin", lambda function, wait=False: world.record("builtin", function))
    monkeypatch.setattr(xbmc, "log", lambda message, level=None: world.record("log", message))
    monkeypatch.setattr(time, "sleep", lambda seconds: world.record("sleep", seconds))

    addon = SimpleNamespace(
        getAddonInfo={"profile": PROFILE_URL, "name": ADDON_NAME}.get, getLocalizedString=TEXTS.__getitem__
    )
    args = SimpleNamespace(
        addon=addon,
        addon_name=ADDON_NAME,
        subtitle="de-DE",
        get_arg=lambda key, default=None, cast=None: world.url_args.get(key, default),
    )
    world.ctx = PluginContext(api=world.api, args=args, monitor=FakeMonitor(world))
    return world


# The module is imported inside the helpers, so that a missing module fails the single tests and not the collection.
def _remove(world):
    from resources.lib.watchlist import actions

    listed = list(world.api.series)
    result = actions.remove_from_queue(world.ctx)

    # holds in every situation: at most one removal, of the chosen entry, with a complete backup already on disk
    assert world.values("unexpected request") == []
    assert world.values("add") == []
    assert world.values("remove") in ([], [(world.url_args.get("content_id"), [(True, listed)])])
    return result


def _back_up(world):
    from resources.lib.watchlist import actions

    result = actions.backup_watchlist(world.ctx)

    assert world.steps("add", "remove", "unexpected request") == []
    return result


def _restore(world):
    from resources.lib.watchlist import actions

    files = world.files()
    result = actions.restore_watchlist(world.ctx)

    # holds in every situation: restoring removes nothing, neither entries nor backups
    assert world.steps("remove", "unexpected request") == []
    assert world.files() == files
    return result


def _write_backup(world, ids, automatic=False, age_in_days=0, profile_id=PROFILE_ID, titles=None):
    from resources.lib.watchlist.backup import write_backup
    from resources.lib.watchlist.entries import WatchlistEntry

    ctx = PluginContext(
        api=SimpleNamespace(profile_data=ProfileData({"profile_id": profile_id, "profile_name": "Marta"})),
        args=world.ctx.args,
        monitor=None,
    )
    entries = [WatchlistEntry(content_id, (titles or SERIES)[content_id]) for content_id in ids]
    return write_backup(ctx, entries, automatic=automatic, now=NOW - timedelta(days=age_in_days))


def _logged(world, text=""):
    return any(text in str(message) for message in world.values("log"))


def _assert_ok_dialogs(world, *messages):
    assert world.values("ok") == [(ADDON_NAME, message) for message in messages]


def _assert_refreshed_after_removal(world):
    assert world.values("builtin") == ["Container.Refresh"]
    assert world.steps("remove", "builtin") == ["remove", "builtin"]


def _set_vfs(**attributes):
    def apply(world):
        for name, value in attributes.items():
            setattr(world.vfs, name, value)

    return apply


def _drop_last_entry(raw):
    content = json.loads(raw.decode("utf-8"))
    content["entries"].pop()
    return json.dumps(content).encode("utf-8")


def _without_profile_id(world):
    world.api.profile_data = ProfileData({"profile_name": "Marta"})


def _without_profile(world):
    world.api.profile_data = None


ERRORS = [
    pytest.param(LoginError("boom"), id="login-error"),
    pytest.param(CrunchyrollError("boom"), id="crunchyroll-error"),
    pytest.param(requests.exceptions.ConnectionError("boom"), id="connection-error"),
]
LOAD_FAULTS = [
    *ERRORS,
    pytest.param(None, id="no-answer"),
    pytest.param({"error": "boom"}, id="error-answer"),
    pytest.param({"items": [_item("GRC", "Gamma")]}, id="no-total"),
    pytest.param({"total": 5, "items": []}, id="short-answer"),
    pytest.param({"total": 2, "items": [_item("GRC", "Gamma"), {"panel": {"type": "series"}}]}, id="entry-without-id"),
]
BACKUP_FAULTS = [
    pytest.param(_set_vfs(write_result=False), id="write-returns-false"),
    pytest.param(_set_vfs(write_error=OSError("disk full")), id="write-raises"),
    pytest.param(_set_vfs(can_create_folders=False), id="no-folder"),
    pytest.param(_set_vfs(damage=lambda raw: raw[: len(raw) // 2]), id="file-truncated"),
    pytest.param(_set_vfs(damage=_drop_last_entry), id="entry-missing-in-file"),
    pytest.param(_without_profile_id, id="no-profile-id"),
    pytest.param(_without_profile, id="no-profile"),
]


class TestRemove:
    def test_removes_only_the_chosen_entry(self, world):
        assert _remove(world) is True

        assert world.steps("load", "yesno", "remove") == ["load", "yesno", "remove", "load"]
        assert world.removed_ids == [CHOSEN]
        assert list(world.api.series) == OTHERS
        assert world.values("notification") == ["removed"]
        _assert_ok_dialogs(world)
        _assert_refreshed_after_removal(world)

    def test_complete_automatic_backup_exists_when_the_request_is_sent(self, world):
        _remove(world)

        assert world.values("remove") == [(CHOSEN, [(True, list(SERIES))])]
        assert world.backups() == [(True, list(SERIES))]

    def test_last_remaining_entry_can_be_removed(self, world):
        world.api.series = {CHOSEN: SERIES[CHOSEN]}

        assert _remove(world) is True

        assert world.removed_ids == [CHOSEN]
        assert world.values("notification") == ["removed"]
        _assert_ok_dialogs(world)

    @pytest.mark.parametrize(
        "url_args", [{}, {"content_id": None}, {"content_id": ""}], ids=["missing", "none", "empty"]
    )
    def test_without_content_id_nothing_is_requested(self, world, url_args):
        world.url_args = url_args

        assert _remove(world) is False

        assert world.values("notification") == ["not removed"]
        assert world.steps("load", "yesno", "remove") == []
        assert world.files() == {}

    @pytest.mark.parametrize(
        ("content_id", "series"), [("GROTHER", SERIES), (CHOSEN, {})], ids=["other-id", "empty-watchlist"]
    )
    def test_entry_that_is_not_in_the_watchlist(self, world, content_id, series):
        world.url_args["content_id"] = content_id
        world.api.series = dict(series)

        assert _remove(world) is False

        assert world.values("notification") == ["not removed"]
        assert world.values("builtin") == ["Container.Refresh"]
        assert world.steps("yesno", "remove") == []
        assert world.files() == {}

    @pytest.mark.parametrize(
        "content_id", [" ", "GR", "grc", "GRC/", "GRC\n", "../GRC", "?GRC", "GRC?x=1", "GRCEPISODE"]
    )
    def test_id_that_only_resembles_an_entry_is_never_removed(self, world, content_id):
        world.url_args["content_id"] = content_id

        assert _remove(world) is False

        assert world.steps("yesno", "remove") == []
        assert world.values("notification") == ["not removed"]

    @pytest.mark.parametrize("fault", LOAD_FAULTS)
    def test_incomplete_watchlist_stops_before_the_question(self, world, fault):
        world.api.load_faults[1] = fault

        assert _remove(world) is False

        assert world.values("notification") == ["backup failed, nothing removed"]
        assert world.steps("yesno", "remove") == []
        assert world.files() == {}

    def test_question_names_the_series_and_comes_before_the_backup(self, world):
        _remove(world)

        assert world.values("yesno") == [(ADDON_NAME, 'remove 100% "Größe" %s')]
        assert world.values("files at question") == [{}]

    def test_declined(self, world):
        world.confirms = False

        assert _remove(world) is False

        assert world.steps("load", "yesno", "remove") == ["load", "yesno"]
        assert world.files() == {}
        assert list(world.api.series) == list(SERIES)

    @pytest.mark.parametrize("break_backup", BACKUP_FAULTS)
    def test_failed_backup_prevents_the_removal(self, world, break_backup):
        break_backup(world)

        assert _remove(world) is False

        assert world.values("remove") == []
        assert world.values("notification") == ["backup failed, nothing removed"]
        assert list(world.api.series) == list(SERIES)

    def test_earlier_backup_does_not_replace_a_failed_one(self, world):
        _write_backup(world, SERIES, automatic=True)
        world.vfs.write_result = False

        assert _remove(world) is False

        assert world.values("remove") == []

    @pytest.mark.parametrize("error", [*ERRORS, pytest.param(ValueError("boom"), id="value-error")])
    def test_failed_request(self, world, error):
        world.api.on_remove = lambda content_id: None
        world.api.remove_error = error

        assert _remove(world) is False

        assert world.steps("load", "remove") == ["load", "remove", "load"]
        assert world.values("notification") == ["not removed"]
        assert _logged(world, "boom")
        _assert_ok_dialogs(world)
        _assert_refreshed_after_removal(world)

    def test_timeout_after_the_entry_was_removed(self, world):
        """The error is shown, but the list is still checked and refreshed."""
        world.api.remove_error = LoginError("boom")

        _remove(world)

        assert world.steps("load", "remove") == ["load", "remove", "load"]
        assert world.values("notification") == ["not removed"]
        assert _logged(world, "boom")
        _assert_ok_dialogs(world)
        _assert_refreshed_after_removal(world)

    def test_entry_still_there_after_an_accepted_request(self, world):
        world.api.on_remove = lambda content_id: None

        assert _remove(world) is False

        assert world.values("notification") == ["not removed"]
        _assert_ok_dialogs(world)
        _assert_refreshed_after_removal(world)

    @pytest.mark.parametrize(
        ("remaining", "error", "count", "notification"),
        [
            pytest.param(["GRA", "GRB", "GRD"], None, 1, "removed", id="one-lost"),
            pytest.param([], None, 4, "removed", id="all-lost"),
            pytest.param([], LoginError("boom"), 4, "not removed", id="all-lost-after-error"),
            pytest.param([CHOSEN, "GRA"], None, 3, "not removed", id="chosen-still-there"),
        ],
    )
    def test_other_missing_entries_are_reported(self, world, remaining, error, count, notification):
        """The number does not include the chosen entry."""

        def keep_only_remaining(content_id):
            world.api.series = {content_id: SERIES[content_id] for content_id in remaining}

        world.api.on_remove = keep_only_remaining
        world.api.remove_error = error

        assert _remove(world) is False

        _assert_ok_dialogs(world, f"{count} lost")
        assert world.values("notification") == [notification]
        _assert_refreshed_after_removal(world)

    def test_added_renamed_and_reordered_entries_are_no_loss(self, world):
        def change_the_list(content_id):
            world.api.series = {"GRNEW": "New", "GRE": "Renamed", "GRD": "Delta", "GRB": "Beta", "GRA": "Alpha"}

        world.api.on_remove = change_the_list

        assert _remove(world) is True

        assert world.values("notification") == ["removed"]
        _assert_ok_dialogs(world)

    @pytest.mark.parametrize("fault", LOAD_FAULTS)
    @pytest.mark.parametrize("error", [None, CrunchyrollError("[500]")], ids=["ok", "error"])
    def test_failing_loss_check_tells_the_user(self, world, fault, error):
        """Nobody knows the state of the list: neither success nor failure is claimed, and no number of lost entries."""
        world.api.load_faults[2] = fault
        world.api.remove_error = error

        assert _remove(world) is False

        assert world.steps("load", "remove") == ["load", "remove", "load"]
        _assert_ok_dialogs(world, "not checked")
        assert world.values("notification") == []
        assert world.steps("remove", "ok", "builtin") == ["remove", "ok", "builtin"]
        check = max(position for position, (name, _) in enumerate(world.events) if name == "load")
        assert "log" in [name for name, _ in world.events[check:]]
        _assert_refreshed_after_removal(world)

    def test_timeout_after_the_entry_was_removed_is_not_a_success(self, world):
        world.api.remove_error = LoginError("boom")

        assert _remove(world) is False

        assert list(world.api.series) == OTHERS


def _fail_the_request(world):
    world.api.on_remove = lambda content_id: None
    world.api.remove_error = CrunchyrollError("boom")


NOTIFICATIONS = [
    pytest.param(_remove, lambda world: None, "removed", id="removed"),
    pytest.param(_remove, lambda world: world.url_args.clear(), "not removed", id="no-content-id"),
    pytest.param(
        _remove, lambda world: world.url_args.update(content_id="GROTHER"), "not removed", id="not-in-the-list"
    ),
    pytest.param(
        _remove,
        lambda world: world.api.load_faults.update({1: None}),
        "backup failed, nothing removed",
        id="list-not-loaded",
    ),
    pytest.param(_remove, _set_vfs(write_result=False), "backup failed, nothing removed", id="no-backup"),
    pytest.param(_remove, _fail_the_request, "not removed", id="request-failed"),
    pytest.param(_back_up, _set_vfs(write_result=False), "backup failed", id="back-up-failed"),
    pytest.param(
        _restore,
        lambda world: (_write_backup(world, SERIES), setattr(world.vfs, "listdir_error", OSError("boom"))),
        "backups not readable",
        id="backups-not-readable",
    ),
    pytest.param(
        _restore,
        lambda world: (_write_backup(world, SERIES), world.api.load_faults.update({1: None})),
        "queue not loaded",
        id="restore-without-list",
    ),
]


@pytest.mark.parametrize(("action", "prepare", "message"), NOTIFICATIONS)
def test_icon_of_the_notification(world, action, prepare, message):
    """Only a success is shown with the information icon."""
    prepare(world)

    action(world)

    icon = xbmcgui.NOTIFICATION_INFO if message == "removed" else xbmcgui.NOTIFICATION_ERROR
    assert world.values("notification") == [message]
    assert world.values("notification icon") == [icon]


class TestBackup:
    def test_saves_all_entries_and_names_the_file(self, world):
        assert _back_up(world) is True

        (filename,) = world.files()
        assert re.fullmatch(r"watchlist_\d{4}-\d{2}-\d{2}_\d{6}\.json", filename)
        assert world.backups() == [(False, list(SERIES))]
        _assert_ok_dialogs(world, f"5 saved to {filename}")

    @pytest.mark.parametrize("fault", LOAD_FAULTS)
    def test_incomplete_watchlist_is_not_saved(self, world, fault):
        world.api.load_faults[1] = fault

        assert _back_up(world) is False

        assert world.files() == {}
        assert world.values("notification") == ["backup failed"]
        assert _logged(world)
        _assert_ok_dialogs(world)

    @pytest.mark.parametrize("break_backup", BACKUP_FAULTS)
    def test_failed_backup_is_not_reported_as_saved(self, world, break_backup):
        break_backup(world)

        assert _back_up(world) is False

        assert world.values("notification") == ["backup failed"]
        assert _logged(world)
        _assert_ok_dialogs(world)


class TestRestoreSelection:
    def test_unreadable_backup_folder(self, world):
        _write_backup(world, SERIES)
        world.vfs.listdir_error = OSError("boom")

        assert _restore(world) is False

        assert world.values("notification") == ["backups not readable"]
        assert _logged(world, "boom")
        assert world.steps("select", "yesno", "add") == []

    @pytest.mark.parametrize(
        "prepare",
        [
            pytest.param(lambda world: None, id="none"),
            pytest.param(lambda world: _write_backup(world, SERIES, profile_id=OTHER_PROFILE_ID), id="other-profile"),
            pytest.param(lambda world: world.put_file("watchlist_1.json", b'{"version": 1, "ent'), id="damaged"),
        ],
    )
    def test_no_usable_backup(self, world, prepare):
        prepare(world)

        assert _restore(world) is False

        _assert_ok_dialogs(world, "no backups")
        assert world.steps("select", "yesno", "add") == []

    def test_list_shows_own_backups_newest_first(self, world):
        _write_backup(world, ["GRA"], age_in_days=2)
        _write_backup(world, SERIES, automatic=True, age_in_days=1)
        _write_backup(world, ["GRA", "GRB"])
        _write_backup(world, SERIES, profile_id=OTHER_PROFILE_ID, age_in_days=3)
        world.put_file("watchlist_foreign.json", b"[]")
        world.selects = -1

        _restore(world)

        assert world.values("select") == [
            (
                "restore queue",
                [
                    "2026-12-29 20:15:00 - 2 entries",
                    "2026-12-28 20:15:00 - 5 entries (automatic)",
                    "2026-12-27 20:15:00 - 1 entries",
                ],
            )
        ]

    def test_nothing_selected(self, world):
        world.api.series = {}
        _write_backup(world, SERIES)
        world.selects = -1

        assert _restore(world) is False

        assert world.steps("yesno", "add") == []

    @pytest.mark.parametrize(("position", "expected"), [(0, ["GRA"]), (1, ["GRB"]), (2, ["GRD"])])
    def test_selected_backup_is_restored(self, world, position, expected):
        world.api.series = {}
        for age, content_id in enumerate(["GRA", "GRB", "GRD"]):
            _write_backup(world, [content_id], age_in_days=age)
        world.selects = position

        _restore(world)

        assert world.added_ids == expected


@pytest.fixture
def lost(world):
    """Everything but one entry is gone from the watchlist, and there is a backup of all."""

    def _lost(remaining=("GRB",), saved=tuple(SERIES)):
        _write_backup(world, saved)
        world.api.series = {content_id: SERIES[content_id] for content_id in remaining}
        return world

    return _lost


class TestRestoreEntries:
    @pytest.mark.parametrize("fault", LOAD_FAULTS)
    def test_current_watchlist_cannot_be_loaded(self, lost, fault):
        world = lost()
        world.api.load_faults[1] = fault

        assert _restore(world) is False

        assert world.values("notification") == ["queue not loaded"]
        assert world.steps("yesno", "add") == []

    def test_nothing_is_missing(self, world):
        """Only the ids count: a title may have changed, and the watchlist may have grown since the backup."""
        _write_backup(world, ["GRB", "GRA"], titles={"GRA": "Old title", "GRB": "Beta"})

        assert _restore(world) is True

        _assert_ok_dialogs(world, "nothing missing")
        assert world.steps("yesno", "add") == []

    def test_question_names_the_number_of_missing_entries(self, lost):
        world = lost()

        _restore(world)

        assert world.values("yesno") == [(ADDON_NAME, "add 4")]
        assert world.steps("yesno", "add")[:2] == ["yesno", "add"]

    def test_declined(self, lost):
        world = lost()
        world.confirms = False

        assert _restore(world) is False

        assert world.values("add") == []

    def test_adds_missing_entries_last_one_first(self, lost):
        world = lost()

        assert _restore(world) is True

        assert world.values("add") == [("GRE", "de-DE"), ("GRD", "de-DE"), ("GRC", "de-DE"), ("GRA", "de-DE")]
        assert list(world.api.series) == ["GRA", "GRC", "GRD", "GRE", "GRB"]
        _assert_ok_dialogs(world, "4 of 4 restored")
        assert world.values("notification") == []

    def test_progress_names_the_entry_being_added(self, lost):
        world = lost()

        _restore(world)

        shown = None
        shown_at_request = []
        for name, value in world.events:
            if name == "progress message":
                shown = value
            elif name == "add":
                shown_at_request.append(shown)
        assert shown_at_request == [f"entry {number} of 4" for number in (1, 2, 3, 4)]
        assert all(isinstance(percent, int) and 0 <= percent <= 100 for percent in world.values("progress percent"))

    def test_entry_that_is_already_there_counts_as_restored(self, lost):
        world = lost()
        world.api.add_outcomes = {2: False}

        assert _restore(world) is True

        _assert_ok_dialogs(world, "4 of 4 restored")

    def test_removal_that_wiped_everything_can_be_undone(self, world):
        """The way back from the accident this feature is built for: automatic backup, then restore."""
        world.api.on_remove = lambda content_id: world.api.series.clear()
        _remove(world)
        assert world.api.series == {}
        world.events.clear()

        assert _restore(world) is True

        assert list(world.api.series) == list(SERIES)

    def test_second_run_continues_after_a_cancelled_one(self, lost):
        world = lost(remaining=())
        world.cancel_when = lambda: len(world.added_ids) == 2
        assert _restore(world) is False
        assert world.added_ids == ["GRE", "GRD"]

        world.events.clear()
        world.cancel_when = lambda: False
        world._cancelled = False

        assert _restore(world) is True
        assert world.added_ids == ["GRC", "GRB", "GRA"]
        assert list(world.api.series) == list(SERIES)


class TestRestorePace:
    @pytest.mark.parametrize(
        "outcomes", [{}, {1: CrunchyrollError("boom"), 3: False}], ids=["all-added", "error-and-already-there"]
    )
    def test_pause_of_four_to_seven_seconds_in_small_steps_between_requests_only(self, lost, outcomes):
        world = lost(remaining=())
        world.api.add_outcomes = outcomes

        _restore(world)

        before, *between, after = world.waits_around_adds()
        assert before == []
        assert len(between) == 4
        for steps in between:
            assert all(0 < step <= 1 for step in steps)
            assert 4 - 1e-6 <= sum(steps) <= 7 + 1e-6
        assert after == []
        assert world.values("sleep") == []

    def test_single_entry_needs_no_pause(self, lost):
        world = lost(remaining=OTHERS)

        assert _restore(world) is True

        assert world.added_ids == [CHOSEN]
        assert world.steps("wait", "sleep") == []


class TestRestoreInterrupted:
    def test_cancel_during_a_pause_stops_quickly(self, lost):
        world = lost()
        world.cancel_when = lambda: len(world.added_ids) == 1 and world.waited >= 2

        assert _restore(world) is False

        assert world.added_ids == ["GRE"]
        assert 2 <= world.waited <= 3
        _assert_ok_dialogs(world, "1 of 4 restored")

    def test_cancel_after_the_last_entry_is_still_a_success(self, lost):
        world = lost()
        world.cancel_when = lambda: len(world.added_ids) == 4

        assert _restore(world) is True

        _assert_ok_dialogs(world, "4 of 4 restored")

    def test_shutdown_during_a_pause_stops_quickly_without_a_dialog(self, lost):
        world = lost()
        world.abort_when = lambda: len(world.added_ids) == 1 and world.waited >= 2

        assert _restore(world) is False

        assert world.added_ids == ["GRE"]
        assert 2 <= world.waited <= 3
        assert world.steps("ok", "notification") == []

    @pytest.mark.parametrize("error", ERRORS)
    @pytest.mark.parametrize("number", [1, 4], ids=["first", "last"])
    def test_shutdown_during_a_failing_request_shows_no_dialog(self, lost, error, number):
        world = lost()
        world.api.add_outcomes = {number: error}
        world.abort_when = lambda: len(world.added_ids) == number

        assert _restore(world) is False

        assert len(world.added_ids) == number
        assert world.steps("ok", "notification") == []

    def test_shutdown_during_the_last_request_shows_no_dialog(self, lost):
        world = lost()
        world.abort_when = lambda: len(world.added_ids) == 4

        _restore(world)

        assert world.steps("ok", "notification") == []


def _save_ten_lost_entries(world):
    titles = {f"GRX{number}": f"Series {number}" for number in range(10)}
    world.api.titles = titles
    _write_backup(world, titles, titles=titles)
    world.api.series = {}


class TestRestoreErrors:
    def test_single_error_is_logged_and_the_rest_is_added(self, lost):
        world = lost()
        world.api.add_outcomes = {2: CrunchyrollError("boom")}

        assert _restore(world) is False

        assert world.added_ids == ["GRE", "GRD", "GRC", "GRA"]
        assert _logged(world, "boom")
        _assert_ok_dialogs(world, "3 of 4 restored")
        assert world.values("notification") == []

    @pytest.mark.parametrize(
        ("failing", "requested", "restored", "asked"),
        [
            pytest.param([1, 2, 3], 3, 0, [3], id="from-the-start"),
            pytest.param([2, 3, 4], 4, 1, [4], id="after-a-success"),
            pytest.param([1, 2, 4, 5], 5, 1, [], id="interrupted-by-a-success"),
        ],
    )
    @pytest.mark.parametrize("success", [True, False], ids=["added", "already-there"])
    def test_three_errors_in_a_row_ask_and_no_stops(self, lost, failing, requested, restored, asked, success):
        world = lost(remaining=())
        world.go_on_answers = [False]
        world.api.add_outcomes = {
            number: CrunchyrollError("boom") if number in failing else success for number in range(1, 6)
        }

        assert _restore(world) is False

        assert len(world.added_ids) == requested
        assert world.questions_to_go_on == asked
        _assert_ok_dialogs(world, f"{restored} of 5 restored")

    def test_entries_behind_three_hopeless_ones_are_restored_after_yes(self, lost):
        world = lost(remaining=())
        world.api.refused = {"GRE", "GRD", "GRC"}

        assert _restore(world) is False

        assert world.added_ids == ["GRE", "GRD", "GRC", "GRB", "GRA"]
        assert list(world.api.series) == ["GRA", "GRB"]
        assert world.values("yesno") == [(ADDON_NAME, "add 5"), (ADDON_NAME, "go on?")]
        assert world.questions_to_go_on == [3]
        _assert_ok_dialogs(world, "2 of 5 restored")
        assert world.values("notification") == []

    def test_no_stops_before_the_next_entry(self, lost):
        world = lost(remaining=())
        world.api.refused = {"GRE", "GRD", "GRC"}
        world.go_on_answers = [False]

        assert _restore(world) is False

        assert world.added_ids == ["GRE", "GRD", "GRC"]
        assert world.questions_to_go_on == [3]
        _assert_ok_dialogs(world, "0 of 5 restored")
        assert world.steps("progress close", "ok") == ["progress close", "ok"]

    def test_next_entry_after_yes_follows_the_normal_pause(self, lost):
        world = lost(remaining=())
        world.api.refused = {"GRE", "GRD", "GRC"}

        _restore(world)

        assert world.questions_to_go_on == [3]
        between = world.waits_around_adds()[3]
        assert all(0 < step <= 1 for step in between)
        assert 4 - 1e-6 <= sum(between) <= 7 + 1e-6

    @pytest.mark.parametrize(
        ("failing", "asked", "restored"),
        [
            pytest.param(range(1, 11), [3, 6, 9], 0, id="all-fail"),
            pytest.param([1, 2, 3, 4, 5], [3], 5, id="two-more-errors"),
            pytest.param([1, 2, 3, 4, 5, 6], [3, 6], 4, id="three-more-errors"),
            pytest.param([1, 2, 3, 5, 6, 7], [3, 7], 4, id="success-then-three-errors"),
        ],
    )
    def test_count_starts_again_after_yes(self, world, failing, asked, restored):
        _save_ten_lost_entries(world)
        world.api.add_outcomes = {number: CrunchyrollError("boom") for number in failing}

        assert _restore(world) is False

        assert len(world.added_ids) == 10
        assert world.questions_to_go_on == asked
        _assert_ok_dialogs(world, f"{restored} of 10 restored")

    def test_second_question_can_be_answered_with_no(self, world):
        _save_ten_lost_entries(world)
        world.api.add_outcomes = {number: CrunchyrollError("boom") for number in range(1, 11)}
        world.go_on_answers = [True, False]

        assert _restore(world) is False

        assert len(world.added_ids) == 6
        assert world.questions_to_go_on == [3, 6]
        _assert_ok_dialogs(world, "0 of 10 restored")

    @pytest.mark.parametrize(
        ("remaining", "refused", "message"),
        [
            pytest.param((), {"GRC", "GRB", "GRA"}, "2 of 5 restored", id="last-three-of-five"),
            pytest.param(("GRB", "GRA"), {"GRE", "GRD", "GRC"}, "0 of 3 restored", id="only-three-missing"),
        ],
    )
    def test_no_question_if_the_failing_entry_was_the_last_one(self, lost, remaining, refused, message):
        world = lost(remaining=remaining)
        world.api.refused = refused

        assert _restore(world) is False

        assert world.questions_to_go_on == []
        _assert_ok_dialogs(world, message)

    def test_no_question_while_kodi_is_shutting_down(self, lost):
        world = lost(remaining=())
        world.api.refused = {"GRE", "GRD", "GRC"}
        world.abort_when = lambda: len(world.added_ids) == 3

        assert _restore(world) is False

        assert len(world.added_ids) == 3
        assert world.questions_to_go_on == []
        assert world.steps("ok", "notification") == []

    @pytest.mark.parametrize(
        "error", [LoginError("boom"), requests.exceptions.ConnectionError("boom"), ValueError("boom")], ids=repr
    )
    def test_any_other_error_stops_at_once(self, lost, error):
        world = lost()
        world.api.add_outcomes = {2: error}

        assert _restore(world) is False

        assert world.added_ids == ["GRE", "GRD"]
        assert _logged(world, "boom")
        _assert_ok_dialogs(world, "1 of 4 restored")
        assert world.values("notification") == []

    @pytest.mark.parametrize(
        "prepare",
        [
            pytest.param(lambda world: None, id="success"),
            pytest.param(lambda world: setattr(world, "cancel_when", lambda: world.added_ids != []), id="cancel"),
            pytest.param(lambda world: setattr(world, "abort_when", lambda: world.added_ids != []), id="shutdown"),
            pytest.param(lambda world: world.api.add_outcomes.update({1: LoginError("boom")}), id="login-error"),
            pytest.param(lambda world: world.api.add_outcomes.update({1: ValueError("boom")}), id="other-error"),
        ],
    )
    def test_progress_dialog_is_always_closed(self, lost, prepare):
        world = lost()
        prepare(world)

        _restore(world)

        assert world.steps("progress open", "progress close")[0] == "progress open"
        assert world.steps("progress open", "progress close")[-1] == "progress close"


class FakeTransport:
    """Stands in for the scraper of the real API client and notes method and final address of every request."""

    def __init__(self):
        self.series = dict(SERIES)
        self.sent = []

    def request(self, method, url, params=None, data=None, **kwargs):
        final = requests.Request(method, url, params=params).prepare().url
        self.sent.append((method, final, data, kwargs.get("json"), kwargs.get("allow_redirects", True)))

        response = requests.Response()
        response.status_code = 200
        response.encoding = "utf-8"
        response.headers["Content-Type"] = "application/json"
        response._content = b""
        if method == "GET":
            start = int((params or {}).get("start", 0))
            page = list(self.series.items())[start : start + PAGE_SIZE]
            body = {"total": len(self.series), "items": [_item(content_id, title) for content_id, title in page]}
            response._content = json.dumps(body).encode("utf-8")
        elif method == "DELETE":
            self.series.pop(url.rsplit("/", 1)[-1], None)
        return response


def test_removal_with_the_real_api_client_sends_one_delete_for_the_series(world, monkeypatch):
    from resources.lib.watchlist import actions

    def refuse(*args, **kwargs):
        pytest.fail("a test tried to send a real request")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)
    transport = FakeTransport()
    api = API()
    api.account_data = AccountData(
        {
            "access_token": "test_access_token",
            "refresh_token": "test_refresh_token",
            "token_type": "Bearer",
            "expires": date_to_str(get_date() + timedelta(hours=1)),
            "account_id": ACCOUNT_ID,
            "default_audio_language": "ja-JP",
        }
    )
    api.profile_data = ProfileData({"profile_id": PROFILE_ID, "profile_name": "Marta"})
    api.http.send = refuse
    monkeypatch.setattr(api.auth_manager, "create_auth_scraper", lambda: transport)
    monkeypatch.setattr(api.auth_manager, "refresh_session", refuse)

    assert actions.remove_from_queue(PluginContext(api=api, args=world.ctx.args, monitor=world.ctx.monitor)) is True

    list_url = API.WATCHLIST_LIST_ENDPOINT.format(ACCOUNT_ID)
    delete_url = f"https://beta-api.crunchyroll.com/content/v2/{ACCOUNT_ID}/watchlist/{CHOSEN}"
    methods = [method for method, *_ in transport.sent]
    # three pages of the five entries before, two pages of the four entries after
    assert methods == ["GET", "GET", "GET", "DELETE", "GET", "GET"]
    assert all(url.startswith(f"{list_url}?") for method, url, *_ in transport.sent if method == "GET")
    assert transport.sent[3] == ("DELETE", delete_url, None, None, False)
    assert list(transport.series) == OTHERS
