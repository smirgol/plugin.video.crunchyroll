"""Unit tests for VideoPlayer ctx migration.

TDD: written before implementation.
"""

import threading
from unittest.mock import MagicMock, call, patch
from urllib.parse import urlencode

import pytest
import requests

from resources.lib.context import PluginContext
from resources.lib.gui import SkipModalDialog
from resources.lib.models.exceptions import CrunchyrollError
from resources.lib.videoplayer import VideoPlayer, update_playhead


@pytest.fixture
def video_player_ctx(ctx):
    """Provide a VideoPlayer constructed with ctx."""
    with patch("resources.lib.videoplayer.xbmc.Player") as mock_player:
        player = VideoPlayer(ctx)
        player._player = mock_player.return_value
        yield player


class TestVideoPlayerInit:
    @patch("resources.lib.videoplayer.xbmc.Player")
    def test_can_be_constructed_with_ctx(self, mock_player, ctx):
        player = VideoPlayer(ctx)
        assert player._ctx is ctx

    @patch("resources.lib.videoplayer.xbmc.Player")
    def test_requires_ctx(self, mock_player):
        with pytest.raises(TypeError):
            VideoPlayer()


class TestVideoPlayerReadsArgsFromCtx:
    def test_get_video_stream_data_passes_ctx_to_videostream(self, video_player_ctx):
        """VideoPlayer should pass its ctx to VideoStream so stream data comes from ctx."""
        ctx = video_player_ctx._ctx
        ctx.args.get_arg.return_value = "some-stream-id"
        ctx.args.addon.getSetting.return_value = "false"

        mock_stream_data = MagicMock()
        mock_stream_data.stream_url = "https://example.com/stream.mpd"
        mock_stream_data.subtitle_urls = None
        mock_stream_data.token = "token123"

        with patch("resources.lib.videoplayer.VideoStream") as mock_videostream_class:
            mock_videostream_class.return_value.get_player_stream_data.return_value = mock_stream_data
            result = video_player_ctx._get_video_stream_data()

        assert result is True
        mock_videostream_class.assert_called_once_with(ctx)


class TestUpdatePlayhead:
    def test_update_playhead_uses_injected_api_and_args(self):
        """update_playhead should call api.make_scraper_request with injected api and args."""
        api = MagicMock()
        api.account_data.account_id = "ACC123"
        api.PLAYHEADS_ENDPOINT = "https://crunchyroll.com/playheads/{0}"
        args = MagicMock()
        args.addon.getSetting.return_value = "true"

        with patch("resources.lib.videoplayer.xbmc"):
            update_playhead("EP123", 42, api, args)

        api.make_scraper_request.assert_called_once()
        called_kwargs = api.make_scraper_request.call_args.kwargs
        assert called_kwargs["method"] == "POST"
        assert called_kwargs["json_data"]["content_id"] == "EP123"
        assert called_kwargs["json_data"]["playhead"] == 42

    def test_update_playhead_respects_sync_setting(self):
        api = MagicMock()
        args = MagicMock()
        args.addon.getSetting.return_value = "false"

        update_playhead("EP123", 42, api, args)
        api.make_scraper_request.assert_not_called()


class TestClearAllActiveStreams:
    TOKENS = ["tok-secret-1", "tok-secret-2"]

    def _run(self, player, tokens):
        with patch.object(player, "get_active_streams", return_value=list(tokens)), patch.object(
            player, "clear_active_stream"
        ) as mock_clear, patch("resources.lib.videoplayer.crunchy_log") as mock_log:
            player.clear_all_active_streams()
        return mock_clear, mock_log

    def test_clears_each_active_stream_in_order(self, video_player_ctx):
        mock_clear, _ = self._run(video_player_ctx, self.TOKENS)

        assert [c.args for c in mock_clear.call_args_list] == [(token,) for token in self.TOKENS]

    def test_logs_one_line_per_cleared_stream_without_token(self, video_player_ctx):
        _, mock_log = self._run(video_player_ctx, self.TOKENS)

        logged = [" ".join(str(a) for a in (*c.args, *c.kwargs.values())) for c in mock_log.call_args_list]
        for token in self.TOKENS:
            leaking = [line for line in logged if token in line]
            assert not leaking, f"stream token leaked into log: {leaking}"
        assert mock_log.call_count == len(self.TOKENS)

    def test_no_active_streams_neither_clears_nor_logs(self, video_player_ctx):
        mock_clear, mock_log = self._run(video_player_ctx, [])

        mock_clear.assert_not_called()
        mock_log.assert_not_called()


class TestClearActiveStreamWithoutStreamData:
    @pytest.fixture(autouse=True)
    def _episode_and_endpoint(self, video_player_ctx, monkeypatch):
        ctx = video_player_ctx._ctx
        monkeypatch.setattr(ctx.api, "STREAMS_ENDPOINT_CLEAR_STREAM", "https://play/{}/{}")
        monkeypatch.setattr(ctx.args, "get_arg", lambda name, *a, **k: "EP1" if name == "episode_id" else None)

    def test_finished_without_stream_data_does_not_raise(self, video_player_ctx):
        video_player_ctx._stream_data = None

        video_player_ctx.finished()

        video_player_ctx._ctx.api.make_request.assert_not_called()
        assert video_player_ctx.clearedStream is True

    def test_clear_all_active_streams_uses_passed_token_without_stream_data(self, video_player_ctx, monkeypatch):
        video_player_ctx._stream_data = None
        monkeypatch.setattr(video_player_ctx, "get_active_streams", lambda: ["tok1"])

        video_player_ctx.clear_all_active_streams()

        video_player_ctx._ctx.api.make_request.assert_called_once_with(method="DELETE", url="https://play/EP1/tok1")

    def test_clear_active_stream_uses_stream_token_by_default(self, video_player_ctx):
        video_player_ctx._stream_data = MagicMock(token="tok9")

        video_player_ctx.clear_active_stream()

        video_player_ctx._ctx.api.make_request.assert_called_once_with(method="DELETE", url="https://play/EP1/tok9")

    def test_clear_active_stream_without_episode_id_makes_no_request(self, video_player_ctx, monkeypatch):
        monkeypatch.setattr(video_player_ctx._ctx.args, "get_arg", lambda name, *a, **k: None)
        video_player_ctx._stream_data = None

        video_player_ctx.clear_active_stream("tok1")

        video_player_ctx._ctx.api.make_request.assert_not_called()


class TestStreamReleaseOnLoadFailure:
    """A failed load leaves no token behind, so the streams of this device have to be released right away."""

    ERRORS = pytest.mark.parametrize(
        "error_class",
        [CrunchyrollError, requests.exceptions.RequestException],
        ids=["crunchyroll", "request"],
    )
    ACTIVE_STREAMS = {
        "items": [
            {"deviceId": "this-device", "token": "tok-own"},
            {"deviceId": "other-device", "token": "tok-foreign"},
        ]
    }

    @pytest.fixture
    def playback(self, video_player_ctx, monkeypatch):
        """Records api requests, the resolve call and dialogs in the order they happen."""
        ctx = video_player_ctx._ctx
        monkeypatch.setattr(ctx.api, "STREAMS_ENDPOINT_GET_ACTIVE_STREAMS", "https://play/active")
        monkeypatch.setattr(ctx.api, "STREAMS_ENDPOINT_CLEAR_STREAM", "https://play/{}/{}")
        monkeypatch.setattr(ctx.args, "device_id", "this-device")
        monkeypatch.setattr(ctx.args, "argv", ["plugin://test/", "7", ""])
        monkeypatch.setattr(ctx.args, "get_arg", lambda name, default=None: "EP1" if name == "episode_id" else default)

        events = MagicMock()
        events.request.side_effect = lambda method, url: self.ACTIVE_STREAMS if method == "GET" else None
        ctx.api.make_request = events.request

        with patch("resources.lib.videoplayer.VideoStream") as stream_class, patch(
            "resources.lib.videoplayer.xbmcplugin"
        ) as plugin, patch("resources.lib.videoplayer.xbmcgui") as gui, patch("resources.lib.videoplayer.xbmc"):
            events.attach_mock(plugin.setResolvedUrl, "resolve")
            events.attach_mock(gui.Dialog.return_value.ok, "dialog")
            events.player = video_player_ctx
            events.stream = stream_class.return_value
            events.item = gui.ListItem.return_value
            yield events

    @ERRORS
    def test_releases_own_stream_after_resolving_and_before_dialog(self, playback, error_class):
        playback.stream.get_player_stream_data.side_effect = error_class("boom")

        result = playback.player._get_video_stream_data()

        assert result is False
        assert [entry[0] for entry in playback.mock_calls] == ["resolve", "request", "request", "dialog"]
        assert playback.mock_calls[:3] == [
            call.resolve(7, False, playback.item),
            call.request(method="GET", url="https://play/active"),
            call.request(method="DELETE", url="https://play/EP1/tok-own"),
        ]

    @ERRORS
    @pytest.mark.parametrize(
        "message,string_id",
        [("Failed to load episode data", 30064), ("403 TOO_MANY_ACTIVE_STREAMS", 30080)],
        ids=["general", "too-many-streams"],
    )
    def test_shows_error_dialog(self, playback, error_class, message, string_id):
        playback.stream.get_player_stream_data.side_effect = error_class(message)

        result = playback.player._get_video_stream_data()

        assert result is False
        playback.resolve.assert_called_once_with(7, False, playback.item)
        playback.dialog.assert_called_once_with(playback.player._ctx.args.addon_name, f"String_{string_id}")

    def test_success_releases_nothing(self, playback):
        playback.stream.get_player_stream_data.return_value = MagicMock(stream_url="https://example.com/stream.mpd")

        result = playback.player._get_video_stream_data()

        assert result is True
        playback.request.assert_not_called()


class TestReadApi:
    def test_playable_item_none_without_stream_data(self, video_player_ctx):
        video_player_ctx._stream_data = None

        assert video_player_ctx.playable_item is None

    def test_playable_item_from_stream_data(self, video_player_ctx):
        sentinel = object()
        video_player_ctx._stream_data = MagicMock(playable_item=sentinel)

        assert video_player_ctx.playable_item is sentinel

    def test_skip_events_empty_without_stream_data(self, video_player_ctx):
        video_player_ctx._stream_data = None

        assert video_player_ctx.skip_events == {}

    def test_skip_events_is_copy(self, video_player_ctx):
        video_player_ctx._stream_data = MagicMock()
        video_player_ctx._stream_data.skip_events_data = {"intro": {"start": 10, "end": 90}}

        result = video_player_ctx.skip_events
        assert result == {"intro": {"start": 10, "end": 90}}

        result.pop("intro")
        assert video_player_ctx._stream_data.skip_events_data == {"intro": {"start": 10, "end": 90}}

    def test_playback_times_when_playing(self, video_player_ctx, monkeypatch):
        monkeypatch.setattr(video_player_ctx, "isPlaying", lambda: True)
        video_player_ctx._player.getTime.return_value = 200.0
        video_player_ctx._player.getTotalTime.return_value = 1440.0

        assert video_player_ctx.playback_times() == (200.0, 1440.0)

    def test_playback_times_none_when_not_playing(self, video_player_ctx, monkeypatch):
        monkeypatch.setattr(video_player_ctx, "isPlaying", lambda: False)

        assert video_player_ctx.playback_times() is None
        video_player_ctx._player.getTime.assert_not_called()

    def test_playback_times_none_when_player_raises(self, video_player_ctx, monkeypatch):
        monkeypatch.setattr(video_player_ctx, "isPlaying", lambda: True)
        video_player_ctx._player.getTime.side_effect = RuntimeError

        assert video_player_ctx.playback_times() is None


class TestAskToSkip:
    @pytest.fixture
    def shown(self, video_player_ctx, monkeypatch):
        calls = []
        monkeypatch.setattr(
            "resources.lib.videoplayer.show_modal_dialog",
            lambda dialog_class, xml, **kwargs: calls.append((dialog_class, xml, kwargs)),
        )
        video_player_ctx._stream_data = MagicMock()
        video_player_ctx._stream_data.skip_events_data = {"credits": {"start": 1400, "end": 1500}}
        return calls

    def test_ask_to_skip_passes_playback_end_watch(self, video_player_ctx, shown):
        video_player_ctx._ask_to_skip("credits")

        kwargs = shown[0][2]
        assert kwargs["is_playing"] == video_player_ctx.isPlaying
        assert kwargs["abort_requested"] is video_player_ctx._ctx.monitor.abortRequested
        assert isinstance(kwargs["stop_event"], threading.Event)
        assert not kwargs["stop_event"].is_set()

    def test_ask_to_skip_uses_fresh_stop_event_per_dialog(self, video_player_ctx, shown):
        video_player_ctx._ask_to_skip("credits")
        video_player_ctx._ask_to_skip("credits")

        assert shown[0][2]["stop_event"] is not shown[1][2]["stop_event"]

    def test_ask_to_skip_keeps_existing_dialog_arguments(self, video_player_ctx, shown):
        """Characterization: existing arguments, may be green before the change."""
        video_player_ctx._ask_to_skip("credits")

        dialog_class, xml, kwargs = shown[0]
        assert dialog_class is SkipModalDialog
        assert xml == "plugin-video-crunchyroll-skip.xml"
        assert kwargs["seconds"] == 10
        assert "seek_time" not in kwargs  # removed on purpose: VideoPlayer seeks itself


class TestPreparePlaybackDrm:
    LICENSE_URL = "https://example.com/license"

    def test_playback_sets_inputstream_properties(self, video_player_ctx):
        """Characterization: the complete set of list item properties set for DRM playback."""
        api = MagicMock()
        api.CRUNCHYROLL_UA = "Crunchyroll Test/1.0"
        api.LICENSE_ENDPOINT = self.LICENSE_URL
        api.account_data.access_token = "access-token"
        args = MagicMock()
        args.argv = ["plugin://plugin.video.crunchyroll/", "1", "resume:false"]
        args.get_arg.side_effect = lambda name, *a, **k: "EP1" if name == "episode_id" else None
        video_player_ctx._ctx = PluginContext(api=api, args=args, monitor=MagicMock())
        video_player_ctx._stream_data = MagicMock(
            stream_url="https://example.com/stream.mpd", token="video-token", subtitle_urls=None
        )
        video_player_ctx._stream_data.playable_item.playhead = 1
        item = video_player_ctx._stream_data.playable_item.to_item.return_value

        with patch("xbmcaddon.Addon") as mock_addon, patch("inputstreamhelper.Helper"):
            mock_addon.return_value.getAddonInfo.return_value = "21.5.26"
            video_player_ctx._prepare_and_start_playback()

        manifest_headers = {
            "User-Agent": "Crunchyroll Test/1.0",
            "Authorization": "Bearer access-token",
        }
        license_headers = {
            "User-Agent": "Crunchyroll Test/1.0",
            "Content-Type": "application/octet-stream",
            "Origin": "https://static.crunchyroll.com",
            "Authorization": "Bearer access-token",
            "x-cr-content-id": "EP1",
            "x-cr-video-token": "video-token",
        }
        properties = {c.args[0]: c.args[1] for c in item.setProperty.call_args_list}
        assert properties == {
            "inputstream": "inputstream.adaptive",
            "inputstream.adaptive.manifest_type": "mpd",
            "inputstream.adaptive.license_type": "com.widevine.alpha",
            "inputstream.adaptive.license_key": f"{self.LICENSE_URL}|{urlencode(license_headers)}|R{{SSM}}|JBlicense",
            "inputstream.adaptive.stream_headers": urlencode(manifest_headers),
            "inputstream.adaptive.manifest_headers": urlencode(manifest_headers),
            "inputstream.adaptive.config": '{"ssl_verify_peer": false}',
        }
