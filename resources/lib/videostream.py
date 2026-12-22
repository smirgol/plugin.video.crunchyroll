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

import asyncio
import datetime
import os
import sys
import tempfile
from typing import Any

import requests
import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib.context import PluginContext
from resources.lib.models.base import Object, PlayableItem
from resources.lib.models.exceptions import CrunchyrollError
from resources.lib.proxy import get_cloudflare_proxy
from resources.lib.utils.api_data import (
    get_cms_object_data_by_ids,
    get_listables_from_response,
    get_playheads_from_api,
    refresh_expiring_token,
    run_in_thread,
)
from resources.lib.utils.api_trace import redact_url
from resources.lib.utils.logging import crunchy_log, log_error_with_trace


class VideoPlayerStreamData(Object):
    """DTO to hold all relevant data for playback"""

    def __init__(self):
        self.stream_url: str | None = None
        self.subtitle_urls: list[str] | None = None
        self.skip_events_data: dict = {}
        self.playheads_data: dict = {}
        # PlayableItem which is about to be played, that contains cms object data
        self.playable_item: PlayableItem | None = None
        # PlayableItem which contains cms obj data of playable_item's parent, if exists
        # (Episodes, not Movies). currently not used.
        self.playable_item_parent: PlayableItem | None = None
        self.token: str | None = None


class VideoStream(Object):
    """Build a VideoPlayerStreamData DTO using args.stream_id

    Will download stream details from cr api and store the appropriate stream url

    It will then check if soft subs are enabled in settings and if so, manage downloading the required subtitles, which
    are then renamed to make kodi label them in a readable way - this is because kodi uses the filename of the subtitles
    to identify the language and the cr files have cryptic filenames, which will render gibberish to the user on kodi
    instead of a proper label

    Finally, it will download any existing skip info, which can be used to skip intros / credits / summaries
    """

    def __init__(
        self,
        ctx: PluginContext,
    ):
        self._ctx = ctx
        self.cache_expiration_time: int = 60 * 60 * 24 * 7  # 7 days
        # cache cleanup
        self._clean_cache_subtitles()

    def get_player_stream_data(self) -> VideoPlayerStreamData | None:
        """retrieve a VideoPlayerStreamData containing stream url + subtitle urls for playback"""

        if not self._ctx.args.get_arg("stream_id"):
            return None

        video_player_stream_data = VideoPlayerStreamData()

        crunchy_log("VideoStream: Starting to retrieve data async")
        async_data = asyncio.run(self._gather_async_data())
        crunchy_log("VideoStream: Finished to retrieve data async")

        api_stream_data = async_data.get("stream_data")
        if not api_stream_data:
            raise CrunchyrollError("Failed to fetch stream data from api")

        video_player_stream_data.stream_url = self._get_stream_url_from_api_data_v2(
            async_data.get("stream_data"),
            api=self._ctx.api,
            args=self._ctx.args,
        )
        video_player_stream_data.subtitle_urls = self._get_subtitles_from_api_data(async_data.get("stream_data"))
        video_player_stream_data.token = async_data.get("stream_data").get("token")

        video_player_stream_data.skip_events_data = async_data.get("skip_events_data")
        video_player_stream_data.playheads_data = async_data.get("playheads_data")
        video_player_stream_data.playable_item = async_data.get("playable_item")
        video_player_stream_data.playable_item_parent = async_data.get("playable_item_parent")

        return video_player_stream_data

    async def _gather_async_data(self) -> dict[str, Any]:
        """gather data asynchronously and return them as a dictionary"""

        # create threads
        refresh_expiring_token(self._ctx.api)
        t_stream_data = run_in_thread(self._get_stream_data_from_api())
        t_skip_events_data = run_in_thread(self._get_skip_events(self._ctx.args.get_arg("episode_id")))
        t_playheads = run_in_thread(
            get_playheads_from_api(
                self._ctx.args.get_arg("episode_id"),
                api=self._ctx.api,
                args=self._ctx.args,
            )
        )
        t_item_data = run_in_thread(
            get_cms_object_data_by_ids(
                [self._ctx.args.get_arg("episode_id")],
                api=self._ctx.api,
                args=self._ctx.args,
            )
        )
        # t_item_parent_data = asyncio.create_task(
        #     get_cms_object_data_by_ids(
        #         [self._ctx.args.get_arg("series_id")],
        #         api=self._ctx.api,
        #         args=self._ctx.args,
        #     )
        # )

        # start async requests and fetch results
        results = await asyncio.gather(t_stream_data, t_skip_events_data, t_playheads, t_item_data)

        item_data = results[3].get(self._ctx.args.get_arg("episode_id"))
        playable_items = get_listables_from_response([item_data], args=self._ctx.args) if item_data else []
        if not playable_items:
            raise CrunchyrollError("Failed to load episode data")

        return {
            "stream_data": results[0] or {},
            "skip_events_data": results[1] or {},
            "playheads_data": results[2] or {},
            "playable_item": playable_items[0],
            "playable_item_parent": None,
            # get_listables_from_response([results[4]])[0] if results[4] else None
        }

    async def _get_stream_data_from_api(self) -> dict | bool:
        """get json stream data from cr api for given args.stream_id using new endpoint b/c drm"""

        api = self._ctx.api
        args = self._ctx.args

        # from utils import crunchy_log
        # Use AndroidTV streaming endpoint for all sessions (device-only auth)
        stream_endpoint = api.STREAMS_ENDPOINT_DRM_ANDROID_TV
        crunchy_log("Using AndroidTV streaming endpoint")

        stream_url = stream_endpoint.format(args.get_arg("episode_id"))
        crunchy_log(f"Stream URL: {stream_url}")
        crunchy_log(f"Current API User-Agent: {api.CRUNCHYROLL_UA}")
        crunchy_log(f"Current API Headers User-Agent: {api.api_headers.get('User-Agent', 'Unknown')}", xbmc.LOGDEBUG)

        # Use CloudScraper for AndroidTV endpoint (www.crunchyroll.com is Cloudflare protected)
        crunchy_log("Using CloudScraper for AndroidTV streaming endpoint")
        req = api.make_scraper_request(
            method="GET",
            url=stream_url,
            params={
                "preferred_audio_language": api.account_data.default_audio_language,
                "force_locale": "",
            },
            auto_refresh=True,
        )

        # check for error
        if "error" in req or req is None:
            item = xbmcgui.ListItem(args.get_arg("title", "Title not provided"))
            xbmcplugin.setResolvedUrl(int(args.argv[1]), False, item)
            xbmcgui.Dialog().ok(args.addon_name, args.addon.getLocalizedString(30064))
            return False

        return req

    @staticmethod
    def _get_stream_url_from_api_data_v2(api_data: dict, api, args) -> str | None:
        """uses new endpoint to retrieve encryption data along with stream url"""

        try:
            if args.addon.getSetting("soft_subtitles") == "false":
                url = api_data.get("hardSubs") or {}

                if args.subtitle in url:
                    url = url[args.subtitle]["url"]
                elif args.subtitle_fallback in url:
                    url = url[args.subtitle_fallback]["url"]
                else:
                    url = api_data["url"]
            else:
                url = api_data["url"]

            # Proxy Cloudflare-protected manifest URLs
            if url and "www.crunchyroll.com" in url:
                proxy = get_cloudflare_proxy(
                    user_agent=api.CRUNCHYROLL_UA,
                    auth_token=api.account_data.access_token,
                    token_type=api.account_data.token_type,
                )
                proxied_url = proxy.get_proxied_url(url)
                crunchy_log(f"Proxying manifest URL: {redact_url(url)} -> {redact_url(proxied_url)}")
                url = proxied_url

        except IndexError:
            item = xbmcgui.ListItem(args.get_arg("title", "Title not provided"))
            xbmcplugin.setResolvedUrl(int(args.argv[1]), False, item)
            xbmcgui.Dialog().ok(args.addon_name, args.addon.getLocalizedString(30064))
            return None

        return url

    def _get_subtitles_from_api_data(self, api_stream_data) -> str | None:
        """retrieve appropriate subtitle urls from api data, using local caching and renaming"""

        args = self._ctx.args

        # we only need those urls if soft-subs are enabled in addon settings
        if args.addon.getSetting("soft_subtitles") == "false":
            return None

        subtitles_data_raw = []
        subtitles_url_cached = []
        failed_tracks = 0

        for lang in dict.fromkeys(filter(None, (args.subtitle, args.subtitle_fallback))):
            for key in ("subtitles", "captions"):
                if subtitle_data := (api_stream_data.get(key) or {}).get(lang):
                    subtitles_data_raw.append((subtitle_data, key == "captions"))

        if not subtitles_data_raw:
            return None

        # we need to download the subtitles, cache and rename them to show proper labels in the kodi video player
        for subtitle_data, is_caption in subtitles_data_raw:
            crunchy_log(
                f"found subtitle language {subtitle_data.get('language')}, format {subtitle_data.get('format')}"
                f"{' [cc]' if is_caption else ''}"
            )
            try:
                cache_result = self._get_subtitle_from_cache(
                    subtitle_data.get("url", ""),
                    subtitle_data.get("language", ""),
                    subtitle_data.get("format", ""),
                    is_caption=is_caption,
                )
            except CrunchyrollError as e:
                failed_tracks += 1
                crunchy_log(f"Skipping subtitle track: {redact_url(str(e))}", xbmc.LOGERROR)
                continue

            if cache_result is not None:
                subtitles_url_cached.append(cache_result)

        if failed_tracks and not subtitles_url_cached:
            raise CrunchyrollError("Failed to retrieve any subtitle track")

        return subtitles_url_cached if subtitles_url_cached is not None else None

    def _fetch_subtitle(self, subtitle_url: str, subtitle_language: str) -> str | None:
        """fetch a subtitle from given URL"""

        api = self._ctx.api

        try:
            if "~hmac=" in subtitle_url:
                # direct url to subtitle: the signed cdn url authorizes the download and the body is raw subtitle
                # text. make_request() would send our bearer token and CMS params to the CDN and only accepts a fixed
                # set of content types as text.
                subtitles_req = requests.get(subtitle_url, timeout=30)
                subtitles_req.raise_for_status()
                # server doesn't set encoding, so requests would use iso8859-1 otherwise
                subtitles_req.encoding = "utf-8"
                subtitle_data = subtitles_req.text
            else:
                # api request streams
                subtitles_req = api.make_request(
                    method="GET",
                    url=subtitle_url,
                )
                subtitle_data = subtitles_req.get("data")
        except Exception as e:
            crunchy_log(
                f"error in requesting subtitle data from api: {redact_url(str(e))}",
                xbmc.LOGERROR,
            )
            raise CrunchyrollError(f"Failed to download subtitle for language {subtitle_language}") from e

        return subtitle_data

    def _cache_subtitle(
        self, subtitle_url: str, subtitle_language: str, subtitle_format: str, is_caption: bool = False
    ) -> bool:
        """cache a subtitle from the given url and rename it for kodi to label it correctly"""

        args = self._ctx.args

        subtitle_data = self._fetch_subtitle(subtitle_url, subtitle_language)

        if not subtitle_data:
            # error
            raise CrunchyrollError("Returned data is not text")

        cache_target = xbmcvfs.translatePath(self.get_cache_path() + args.get_arg("stream_id") + "/")
        xbmcvfs.mkdirs(cache_target)

        cache_file = self.get_cache_file_name(subtitle_language, subtitle_format, is_caption)

        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_target, delete=False) as file:
                temporary_path = file.name
                result = file.write(subtitle_data)

            if result <= 0:
                return False

            os.replace(temporary_path, os.path.join(cache_target, cache_file))
        except OSError as e:
            raise CrunchyrollError(f"Failed to cache subtitle for language {subtitle_language}") from e
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)

        return True

    def _get_subtitle_from_cache(
        self, subtitle_url: str, subtitle_language: str, subtitle_format: str, is_caption: bool = False
    ) -> str | None:
        """try to get a subtitle using its url, language info and format either from cache or api"""

        args = self._ctx.args

        if not subtitle_url or not subtitle_language or not subtitle_format:
            crunchy_log("get_subtitle_from_cache: missing argument", xbmc.LOGERROR)
            return None

        # prepare the filename for the subtitles
        cache_file = self.get_cache_file_name(subtitle_language, subtitle_format, is_caption)

        # build full path to cached file
        cache_target = xbmcvfs.translatePath(self.get_cache_path() + args.get_arg("stream_id") + "/") + cache_file

        # check if cached file exists
        if not xbmcvfs.exists(cache_target):
            # download and cache file
            if not self._cache_subtitle(subtitle_url, subtitle_language, subtitle_format, is_caption):
                # log error
                log_error_with_trace("Failed to write subtitle to cache")
                return None

        cache_file_url = (
            "special://userdata/addon_data/plugin.video.crunchyroll/cache_subtitles/"
            + args.get_arg("stream_id")
            + "/"
            + cache_file
        )

        return cache_file_url

    def _clean_cache_subtitles(self) -> bool:
        """clean up all cached subtitles"""

        expires = datetime.datetime.now() - datetime.timedelta(seconds=self.cache_expiration_time)

        cache_base_dir = self.get_cache_path()
        dirs, files = xbmcvfs.listdir(cache_base_dir)

        for cache_dir in dirs:
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(cache_base_dir, cache_dir)))
            if mtime < expires:
                crunchy_log(f"Cache dir {os.path.join(cache_base_dir, cache_dir)} is older than 7 days - removing")
                xbmcvfs.rmdir(os.path.join(cache_base_dir, cache_dir) + "/", force=True)

        return True

    def get_cache_path(self) -> str:
        """return base path for subtitles caching"""

        args = self._ctx.args
        return xbmcvfs.translatePath(args.addon.getAddonInfo("profile") + "cache_subtitles/")

    @staticmethod
    def get_cache_file_name(subtitle_language: str, subtitle_format: str, is_caption: bool = False) -> str:
        """build a file name for the subtitles file that kodi can display with a readable label"""

        # kodi splits the file name at " .-", so e.g. de-DE is split here to control what ends up in the label
        iso_parts = subtitle_language.split("-")

        # kodi reads the tokens from the end: the first one it recognizes as a language becomes the language, the rest
        # the label. so region tokens go before the language token (BR alone would be read as breton). leading
        # non-alphanumeric characters get trimmed, so "[cc]" must not come first.
        # a region that merely repeats the language (de-DE) is dropped
        regions = [part for part in iso_parts[1:] if part.lower() != iso_parts[0].lower()]
        tokens = regions + [iso_parts[0]] + (["[cc]"] if is_caption else [])
        filename = xbmcvfs.makeLegalFilename(".".join(tokens) + "." + subtitle_format)

        # for some reason, makeLegalFilename likes to append a '/' at the end, effectively making the file a directory
        if filename.endswith("/"):
            filename = filename[:-1]

        # have to use filesystemencoding since filename contains non ascii characters in some language (such as french)
        # and kodi file system encoding can be set to ASCII
        return filename.encode(sys.getfilesystemencoding(), "ignore").decode(sys.getfilesystemencoding())

    async def _get_skip_events(self, episode_id) -> dict | None:
        """fetch skip events data from api and return a prepared object for supported skip types if data is valid"""

        api = self._ctx.api
        args = self._ctx.args

        # if none of the skip options are enabled in setting, don't fetch that data
        if (
            args.addon.getSetting("enable_skip_intro") != "true"
            and args.addon.getSetting("enable_skip_credits") != "true"
        ):
            return None

        try:
            crunchy_log(f"Requesting skip data from {api.SKIP_EVENTS_ENDPOINT.format(episode_id)}")

            # api request streams
            req = api.make_unauthenticated_request(
                method="GET",
                url=api.SKIP_EVENTS_ENDPOINT.format(episode_id),
            )
        except (requests.exceptions.RequestException, CrunchyrollError):
            try:
                # Some streams raise a 403 on SKIP_EVENTS endpoint but skip data are available in INTRO_V2 endpoint
                intro_req = api.make_unauthenticated_request(
                    method="GET",
                    url=api.INTRO_V2_ENDPOINT.format(episode_id),
                )
                req = {
                    "intro": {
                        "start": intro_req.get("startTime"),
                        "end": intro_req.get("endTime"),
                    }
                }
            except (requests.exceptions.RequestException, CrunchyrollError):
                # can be okay for e.g. movies, thus only log error, but don't show notification
                crunchy_log(
                    "_get_skip_events: error in requesting skip events data from api. possibly no data available",
                    False,
                )
                return None

        if not req or "error" in req:
            crunchy_log("_get_skip_events: error in requesting skip events data from api (2)")
            return None

        # prepare the data a bit
        supported_skips = ["intro", "credits"]
        prepared = dict()
        for skip_type in supported_skips:
            if (
                req.get(skip_type)
                and req.get(skip_type).get("start") is not None
                and req.get(skip_type).get("end") is not None
            ):
                prepared.update(
                    {skip_type: dict(start=req.get(skip_type).get("start"), end=req.get(skip_type).get("end"))}
                )
                crunchy_log(f"_get_skip_events: check for {skip_type} PASSED", xbmc.LOGINFO)
            else:
                crunchy_log(f"_get_skip_events: check for {skip_type} FAILED", xbmc.LOGINFO)

        if args.addon.getSetting("enable_skip_intro") != "true" and prepared.get("intro"):
            prepared.pop("intro", None)

        if args.addon.getSetting("enable_skip_credits") != "true" and prepared.get("credits"):
            prepared.pop("credits", None)

        # delay the skip a bit if it starts right at the beginning, as it would show before the video otherwise
        if prepared.get("intro") and prepared["intro"]["start"] <= 0.5:
            prepared["intro"]["start"] += 2.0

        return prepared if len(prepared) > 0 else None
