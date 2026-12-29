# Crunchyroll
# based on work by stefanodvx
# Copyright (C) 2023 smirgol
#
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

from datetime import timedelta

import requests
import xbmc

from .auth import INDEX_ENDPOINT, PROFILE_ENDPOINT, PROFILES_LIST_ENDPOINT, AuthManager
from .http_utils import (
    CRUNCHYROLL_UA,
    default_request_headers,
    get_json_from_response,
    is_content_id,
    prepare_delete,
    reject_delete_redirect,
    reject_watchlist_wipe,
)
from .models.account import AccountData, ProfileData
from .models.exceptions import CrunchyrollError, LoginError
from .utils.api_trace import is_trace_enabled, redact_params, redact_url, summarize_response
from .utils.datetime import date_to_str, get_date
from .utils.logging import crunchy_log


class API:
    """Crunchyroll API client.

    Content endpoints are implemented here; authentication is delegated to
    ``AuthManager``.  Public auth helpers remain on this class for backward
    compatibility with callers that expect ``api.is_token_valid()`` etc.
    """

    # User Agent - single source of truth lives in http_utils
    CRUNCHYROLL_UA = CRUNCHYROLL_UA

    # Content endpoints (beta-api) - Keep existing for cross-domain compatibility.
    # Session-bootstrap endpoints are owned by auth.py (single source of truth)
    # and re-exposed here for backward-compatible ``api.INDEX_ENDPOINT`` access.
    INDEX_ENDPOINT = INDEX_ENDPOINT
    PROFILE_ENDPOINT = PROFILE_ENDPOINT
    PROFILES_LIST_ENDPOINT = PROFILES_LIST_ENDPOINT
    SEARCH_ENDPOINT = "https://beta-api.crunchyroll.com/content/v1/search"
    STREAMS_ENDPOINT = "https://beta-api.crunchyroll.com/cms/v2{}/videos/{}/streams"
    STREAMS_ENDPOINT_DRM_ANDROID_TV = "https://www.crunchyroll.com/playback/v2/{}/tv/android_tv/play"
    STREAMS_ENDPOINT_CLEAR_STREAM = "https://cr-play-service.prd.crunchyrollsvc.com/v1/token/{}/{}"
    STREAMS_ENDPOINT_GET_ACTIVE_STREAMS = (
        "https://cr-play-service.prd.crunchyrollsvc.com/playback/v1/sessions/streaming"
    )
    SEASONS_ENDPOINT = "https://www.crunchyroll.com/content/v2/cms/series/{}/seasons"
    EPISODES_ENDPOINT = "https://www.crunchyroll.com/content/v2/cms/seasons/{}/episodes"
    OBJECTS_BY_ID_LIST_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/cms/objects/{}"

    BROWSE_ENDPOINT = "https://beta-api.crunchyroll.com/content/v1/browse"
    # there is also a v2, but that will only deliver content_ids and no details about the entries
    WATCHLIST_LIST_ENDPOINT = "https://beta-api.crunchyroll.com/content/v1/{}/watchlist"
    # only v2 will allow removal of watchlist entries.
    # !!!! be super careful and always provide a content_id, or it will delete the whole playlist! *sighs* !!!!
    WATCHLIST_REMOVE_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/{}/watchlist/{}"
    WATCHLIST_V2_ENDPOINT = "https://www.crunchyroll.com/content/v2/{}/watchlist"
    PLAYHEADS_ENDPOINT = "https://www.crunchyroll.com/content/v2/{}/playheads"
    HISTORY_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/{}/watch-history"
    RESUME_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/discover/{}/history"
    SEASONAL_TAGS_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/discover/seasonal_tags"
    CATEGORIES_ENDPOINT = "https://beta-api.crunchyroll.com/content/v1/tenant_categories"
    SKIP_EVENTS_ENDPOINT = "https://static.crunchyroll.com/skip-events/production/{}.json"  # request w/o auth req.
    INTRO_V2_ENDPOINT = "https://static.crunchyroll.com/datalab-intro-v2/{}.json"

    CRUNCHYLISTS_LISTS_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/{}/custom-lists"
    CRUNCHYLISTS_VIEW_ENDPOINT = "https://beta-api.crunchyroll.com/content/v2/{}/custom-lists/{}"

    # Device code configuration
    DEVICE_CODE_POLL_INTERVAL = 5  # seconds - initial polling interval
    DEVICE_CODE_MAX_INTERVAL = 30  # seconds - maximum polling interval with backoff
    DEVICE_CODE_TIMEOUT = 300  # seconds - device code expiration time (5 minutes)

    ALREADY_IN_WATCHLIST_ERROR = "content.add_watchlist_item_v2.item_already_exists"

    LICENSE_ENDPOINT = "https://cr-license-proxy.prd.crunchyrollsvc.com/v1/license/widevine"

    def __init__(self, locale: str = "en-US", args=None) -> None:
        self.http = requests.Session()
        self.locale: str = locale
        self.args = args
        self.account_data: AccountData = AccountData(dict())
        self.profile_data: ProfileData = ProfileData(dict())
        self.api_headers: dict = default_request_headers()
        self.refresh_attempts = 0
        self.auth_manager = AuthManager(self)

    def start(self) -> None:
        self.auth_manager.start()

    def create_session(
        self,
        action: str = "login",
        profile_id: str | None = None,
        profile_pin: str | None = None,
    ) -> None:
        self.auth_manager.create_session(action=action, profile_id=profile_id, profile_pin=profile_pin)

    def close(self) -> None:
        """Saves cookies and session"""
        # no longer required, data is saved upon session update already

    def delete_account_data(self):
        self.account_data.delete_storage(self.args.addon if self.args else None)

    def destroy(self) -> None:
        """Destroys session"""
        self.account_data.delete_storage(self.args.addon if self.args else None)
        self.profile_data.delete_storage(self.args.addon if self.args else None)

    # Auth surface is delegated entirely to ``AuthManager``.  Public auth helpers
    # stay here for backward compatibility with external callers/tests.

    def is_token_valid(self) -> bool:
        return self.auth_manager.is_token_valid()

    def create_auth_scraper(self):
        return self.auth_manager.create_auth_scraper()

    def request_device_code(self) -> dict | None:
        return self.auth_manager.request_device_code()

    def poll_device_token(self, device_code: str) -> dict:
        return self.auth_manager.poll_device_token(device_code)

    def make_request(
        self,
        method: str,
        url: str,
        headers=None,
        params=None,
        data=None,
        json_data=None,
        is_retry=False,
    ) -> dict | None:
        """
        Make a request through CloudScraper. All Crunchyroll API calls are routed
        through the scraper to handle Cloudflare protection.
        """
        return self.make_scraper_request(
            method=method,
            url=url,
            headers=headers,
            params=params,
            data=data,
            json_data=json_data,
            auto_refresh=True,
            is_retry=is_retry,
        )

    def remove_from_watchlist(self, content_id: str) -> None:
        """Remove a single entry from the watchlist.

        Raises:
            ValueError: For a content or account id that must not be sent
            LoginError: For authentication and network errors
            CrunchyrollError: For API errors
        """
        self._check_watchlist_ids(content_id)
        response = self.make_scraper_request(
            method="DELETE",
            url=self.WATCHLIST_REMOVE_ENDPOINT.format(self.account_data.account_id, content_id),
            auto_refresh=True,
        )
        if response and "error" in response:
            raise CrunchyrollError(f"Failed to remove from watchlist: {response['error']}")

    def add_to_watchlist(self, content_id: str, locale: str) -> bool:
        """Add an entry to the watchlist. Returns False if it is already there.

        Raises:
            ValueError: For a content or account id that must not be sent
            LoginError: For authentication and network errors
            CrunchyrollError: For API errors
        """
        self._check_watchlist_ids(content_id)
        try:
            response = self.make_scraper_request(
                method="POST",
                url=self.WATCHLIST_V2_ENDPOINT.format(self.account_data.account_id),
                json_data={"content_id": content_id},
                params={
                    "locale": locale,
                    "preferred_audio_language": self.account_data.default_audio_language,
                },
                headers={"Content-Type": "application/json"},
                auto_refresh=True,
            )
        except CrunchyrollError as e:
            if self.ALREADY_IN_WATCHLIST_ERROR in str(e):
                return False
            raise

        if response and "error" in response:
            if self.ALREADY_IN_WATCHLIST_ERROR in str(response["error"]):
                return False
            raise CrunchyrollError(f"Failed to add to watchlist: {response['error']}")
        return True

    def _check_watchlist_ids(self, content_id: str) -> None:
        if not is_content_id(content_id):
            raise ValueError(f"Invalid content id: {content_id!r}")
        if not self.account_data.account_id:
            raise ValueError("No account id")

    def make_unauthenticated_request(
        self,
        method: str,
        url: str,
        headers=None,
        params=None,
        data=None,
        json_data=None,
    ) -> dict | None:
        """Send a raw request without any session information

        Crunchyroll domain requests go through cloudscraper; other hosts use
        plain requests to avoid unnecessary challenge-solving overhead.
        """
        reject_watchlist_wipe(method, url)
        use_scraper = any(host in url for host in ("crunchyroll.com", "crunchyrollsvc.com"))
        self._trace_request(method, url, params)

        if use_scraper:
            scraper = self.auth_manager.create_auth_scraper()
            if not scraper:
                raise LoginError("CloudScraper initialization failed")

            r = scraper.request(
                method=method,
                url=url,
                headers=headers,
                params=params,
                data=data,
                json=json_data,
                timeout=30,
                **prepare_delete(method, scraper),
            )
        else:
            req = requests.Request(method, url, data=data, params=params, headers=headers, json=json_data)
            prepped = req.prepare()
            r = self.http.send(prepped, **prepare_delete(method))

        reject_delete_redirect(method, r)
        return self._parse_traced_response(r)

    def _trace_request(self, method: str, url: str, params: dict | None) -> None:
        if is_trace_enabled(self.args):
            crunchy_log(f"API >> {method} {redact_url(url)} {redact_params(params)}", xbmc.LOGINFO)

    @staticmethod
    def _trace_response(r: requests.Response, summary: str) -> None:
        crunchy_log(f"API << HTTP {r.status_code} {summary}", xbmc.LOGINFO)

    def _parse_traced_response(self, r: requests.Response) -> dict | None:
        if not is_trace_enabled(self.args):
            return get_json_from_response(r)

        try:
            parsed = get_json_from_response(r)
        except Exception as e:
            self._trace_response(r, f"{type(e).__name__}: {str(e)[:200]}")
            raise
        self._trace_response(r, summarize_response(parsed))
        return parsed

    def make_scraper_request(
        self,
        method: str,
        url: str,
        headers: dict | None = None,
        params: dict | None = None,
        data: dict | None = None,
        json_data: dict | None = None,
        timeout: int = 30,
        auto_refresh: bool = False,
        is_retry: bool = False,
    ) -> dict | None:
        """
        Make HTTP request using CloudScraper for Cloudflare-protected endpoints.
        Only device authentication is supported.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: Full URL to request
            headers: Optional additional headers
            params: Query parameters
            data: Form data (for application/x-www-form-urlencoded)
            json_data: JSON body data
            timeout: Request timeout in seconds
            auto_refresh: Enable automatic token refresh (for content endpoints)
            is_retry: Internal flag to prevent infinite retry loops

        Returns:
            Parsed JSON response or None

        Raises:
            LoginError: For authentication errors
            CrunchyrollError: For API errors
        """
        reject_watchlist_wipe(method, url)
        params = params or {}
        headers = headers or {}

        if auto_refresh and self.account_data:
            if not self.is_token_valid():
                if not self.account_data.refresh_token:
                    crunchy_log(
                        "CRITICAL: Token expired but no refresh token available - session not properly initialized",
                        xbmc.LOGERROR,
                    )
                    raise LoginError("Not authenticated - please restart plugin and login")

                self.refresh_attempts += 1

                if self.refresh_attempts > 3:
                    crunchy_log(
                        "CRITICAL: Too many refresh attempts, stopping to prevent infinite loop",
                        xbmc.LOGERROR,
                    )
                    raise LoginError("Authentication refresh failed repeatedly - please restart addon")

                crunchy_log(
                    f"Token refresh before scraper request (attempt {self.refresh_attempts}/3)",
                    xbmc.LOGINFO,
                )
                self.auth_manager.refresh_session()

        if self.account_data:
            params.update(
                {
                    "Policy": self.account_data.cms.policy,
                    "Signature": self.account_data.cms.signature,
                    "Key-Pair-Id": self.account_data.cms.key_pair_id,
                }
            )

        if not self.account_data.access_token:
            raise LoginError("Not authenticated")

        auth_headers = {
            "Authorization": f"{self.account_data.token_type} {self.account_data.access_token}",
            "User-Agent": self.CRUNCHYROLL_UA,
        }

        request_headers = {}
        request_headers.update(auth_headers)
        request_headers.update(headers)

        scraper = self.auth_manager.create_auth_scraper()
        if not scraper:
            crunchy_log("CloudScraper initialization failed, cannot proceed", xbmc.LOGERROR)
            raise LoginError("CloudScraper initialization failed")

        try:
            crunchy_log(f"make_scraper_request: {method} {redact_url(url)}", xbmc.LOGDEBUG)
            self._trace_request(method, url, params)

            r = scraper.request(
                method=method,
                url=url,
                headers=request_headers,
                params=params,
                data=data,
                json=json_data,
                timeout=timeout,
                **prepare_delete(method, scraper),
            )

            crunchy_log(f"make_scraper_request response: HTTP {r.status_code}", xbmc.LOGDEBUG)

            if r.status_code == 401 and auto_refresh and not is_retry:
                if is_trace_enabled(self.args):
                    self._trace_response(r, f"retrying after token refresh: {r.text[:200]}")
                crunchy_log("Request failed due to auth error, forcing token refresh and retry", xbmc.LOGERROR)
                self.account_data.expires = date_to_str(get_date() - timedelta(seconds=1))
                return self.make_scraper_request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    data=data,
                    json_data=json_data,
                    timeout=timeout,
                    auto_refresh=auto_refresh,
                    is_retry=True,
                )

            reject_delete_redirect(method, r)
            return self._parse_traced_response(r)

        except (LoginError, CrunchyrollError):
            raise
        except requests.exceptions.Timeout as e:
            crunchy_log(f"CloudScraper request timeout: {redact_url(url)}", xbmc.LOGERROR)
            raise LoginError("Request timeout - check your network connection") from e
        except requests.exceptions.ConnectionError as e:
            crunchy_log(f"CloudScraper connection error: {redact_url(str(e))}", xbmc.LOGERROR)
            raise LoginError("Network connection failed") from e
        except requests.exceptions.RequestException as e:
            error = redact_url(str(e))
            crunchy_log(f"CloudScraper request error: {error}", xbmc.LOGERROR)
            raise LoginError(f"Request failed: {error}") from e
        except Exception as e:
            error = redact_url(str(e))
            crunchy_log(f"Unexpected CloudScraper error: {error}", xbmc.LOGERROR)
            raise LoginError(f"Unexpected error: {error}") from e
