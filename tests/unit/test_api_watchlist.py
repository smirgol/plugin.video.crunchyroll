"""
Unit tests for the write requests on the Crunchyroll watchlist.

A DELETE on the watchlist without an id in the path wipes the whole list of the user. The tests therefore check
that such a request is refused before anything happens, on every request method of the API client.
"""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import requests

import resources.lib.controller as controller
import resources.lib.utils.logging as addon_logging
from resources.lib.api import API
from resources.lib.context import PluginContext
from resources.lib.models.account import AccountData
from resources.lib.models.exceptions import CrunchyrollError, LoginError
from resources.lib.utils.datetime import date_to_str, get_date

ACCOUNT_ID = "acc-1"
CONTENT_ID = "GR9P57W96"
REMOVE_URL = f"https://beta-api.crunchyroll.com/content/v2/{ACCOUNT_ID}/watchlist/{CONTENT_ID}"
ADD_URL = f"https://www.crunchyroll.com/content/v2/{ACCOUNT_ID}/watchlist"
ALREADY_EXISTS = "content.add_watchlist_item_v2.item_already_exists"

VALID_FOR_AN_HOUR = timedelta(hours=1)
EXPIRED = timedelta(hours=-1)

REQUEST_METHODS = ["make_request", "make_scraper_request", "make_unauthenticated_request"]

INVALID_CONTENT_IDS = [
    None,
    "",
    " ",
    "/",
    "abc/",
    "../X",
    "A?b",
    "A#B",
    "gr9p57w96",
    "None",
    "{}",
    "%20",
    f"{CONTENT_ID}\n",
    f"\n{CONTENT_ID}",
    f" {CONTENT_ID}",
    f"{CONTENT_ID}/",
    f"{CONTENT_ID}/..",
    f"{CONTENT_ID},{CONTENT_ID}",
    "\uff11\uff12\uff13",
    123,
    CONTENT_ID.encode(),
    [CONTENT_ID],
]


def _response(body=None, status_code=200):
    response = requests.Response()
    response.status_code = status_code
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/json"
    response._content = b"" if body is None else json.dumps(body).encode("utf-8")
    return response


def _expiry(offset):
    return date_to_str(get_date() + offset)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test may reach the real API, whatever the code under test does."""

    def refuse(*args, **kwargs):
        pytest.fail("a test tried to send a real request")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)


@pytest.fixture
def scraper():
    mock = Mock()
    mock.request.return_value = _response()
    return mock


@pytest.fixture
def api(monkeypatch, scraper):
    """Real API client. Only the scraper, the plain session and the token refresh are replaced."""
    client = API()
    client.account_data = AccountData(
        {
            "access_token": "test_access_token",
            "refresh_token": "test_refresh_token",
            "token_type": "Bearer",
            "expires": _expiry(VALID_FOR_AN_HOUR),
            "account_id": ACCOUNT_ID,
            "default_audio_language": "ja-JP",
            "cms": {"policy": "test_policy", "signature": "test_sig", "key_pair_id": "test_key"},
        }
    )
    client.http = Mock()
    client.http.send.return_value = _response()

    def refresh():
        client.account_data.expires = _expiry(VALID_FOR_AN_HOUR)

    monkeypatch.setattr(client.auth_manager, "create_auth_scraper", Mock(return_value=scraper))
    monkeypatch.setattr(client.auth_manager, "refresh_session", Mock(side_effect=refresh))
    return client


def _assert_nothing_happened(api, scraper):
    api.auth_manager.refresh_session.assert_not_called()
    api.auth_manager.create_auth_scraper.assert_not_called()
    scraper.request.assert_not_called()
    api.http.send.assert_not_called()


def _sent(scraper):
    """(method, url) of every request that went out."""
    return [(call.kwargs["method"], call.kwargs["url"]) for call in scraper.request.call_args_list]


class RequestRecorder:
    """Stands in for API.make_scraper_request and answers with a fixed value or exception."""

    def __init__(self, answer=None):
        self.answer = answer
        self.requests = []

    def __call__(
        self,
        method,
        url,
        headers=None,
        params=None,
        data=None,
        json_data=None,
        timeout=30,
        auto_refresh=False,
        is_retry=False,
    ):
        self.requests.append(
            SimpleNamespace(
                method=method,
                url=url,
                headers=dict(headers or {}),
                params=dict(params or {}),
                data=data,
                json_data=json_data,
                auto_refresh=auto_refresh,
            )
        )
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def answer_with(api, monkeypatch):
    def _answer_with(answer):
        recorder = RequestRecorder(answer)
        monkeypatch.setattr(api, "make_scraper_request", recorder)
        return recorder

    return _answer_with


class TestWipeGuard:
    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("expiry", [VALID_FOR_AN_HOUR, EXPIRED], ids=["valid-token", "expired-token"])
    @pytest.mark.parametrize(
        "path",
        [
            "/watchlist",
            "/watchlist/",
            "/watchlist//",
            f"/watchlist?content_id={CONTENT_ID}",
            f"/watchlist/?content_id={CONTENT_ID}",
            f"/watchlist#{CONTENT_ID}",
            f"/watchlist/#{CONTENT_ID}",
            "/watchlist/ ",
            "/watchlist/%20",
            "/watchlist/None",
            "/watchlist/{}",
            "/watchlist/.",
            "/watchlist/gr9p57w96",
            f"/watchlist//{CONTENT_ID}",
            f"/watchlist/{CONTENT_ID}/",
            f"/watchlist/{CONTENT_ID}/..",
            f"/watchlist/{CONTENT_ID}/{CONTENT_ID}",
            f"/watchlist/{CONTENT_ID},{CONTENT_ID}",
            "/WATCHLIST",
            "/Watchlist/",
            "/watchlist%2F",
            "/%77atchlist",
            "/watchlist%252F",
            "/%2577atchlist",
            "/watchlist%20",
            "/watchlist%20/",
            "/watchlist;x",
            f"/watchlist%3Fcontent_id={CONTENT_ID}",
            "/watchlist%5C",
            "/watchlist%00",
            "/my-watchlist",
            f"/my-watchlist/{CONTENT_ID}",
            f"/my-watchlist/watchlist/{CONTENT_ID}",
            "/watchlist/WATCHLIST",
        ],
    )
    def test_delete_without_exactly_one_id_is_refused(self, api, scraper, request_method, expiry, path):
        api.account_data.expires = _expiry(expiry)

        with pytest.raises(ValueError):
            getattr(api, request_method)(
                method="DELETE", url=f"https://beta-api.crunchyroll.com/content/v2/{ACCOUNT_ID}{path}"
            )

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("method", ["delete", "Delete", "dELETE", "DELETE ", " delete"])
    def test_letter_case_of_the_method_does_not_matter(self, api, scraper, request_method, method):
        with pytest.raises(ValueError):
            getattr(api, request_method)(method=method, url=ADD_URL)

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize(
        "endpoint", [API.WATCHLIST_LIST_ENDPOINT, API.WATCHLIST_V2_ENDPOINT], ids=["list-endpoint", "v2-endpoint"]
    )
    def test_id_in_params_or_body_does_not_replace_the_id_in_the_path(self, api, scraper, request_method, endpoint):
        with pytest.raises(ValueError):
            getattr(api, request_method)(
                method="DELETE",
                url=endpoint.format(ACCOUNT_ID),
                params={"content_id": CONTENT_ID},
                json_data={"content_id": CONTENT_ID},
            )

        _assert_nothing_happened(api, scraper)

    def test_unauthenticated_delete_on_another_host_is_refused(self, api, scraper):
        with pytest.raises(ValueError):
            api.make_unauthenticated_request("DELETE", f"https://example.invalid/content/v2/{ACCOUNT_ID}/watchlist")

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize(
        ("method", "url"),
        [
            pytest.param("DELETE", REMOVE_URL, id="delete-with-id"),
            pytest.param("GET", API.WATCHLIST_LIST_ENDPOINT.format(ACCOUNT_ID), id="get-watchlist"),
            pytest.param("POST", ADD_URL, id="post-watchlist"),
            pytest.param(
                "DELETE", API.STREAMS_ENDPOINT_CLEAR_STREAM.format("GE00380136JAJP", "token-1"), id="playback-session"
            ),
            pytest.param("DELETE", API.CRUNCHYLISTS_VIEW_ENDPOINT.format(ACCOUNT_ID, "list-1"), id="crunchylist"),
            pytest.param(
                "DELETE",
                API.CRUNCHYLISTS_VIEW_ENDPOINT.format(ACCOUNT_ID, "list-1") + "?from=/watchlist",
                id="watchlist-only-in-query",
            ),
        ],
    )
    def test_other_requests_are_sent_unchanged(self, api, scraper, request_method, method, url):
        scraper.request.return_value = _response({"total": 0})

        assert getattr(api, request_method)(method=method, url=url) == {"total": 0}

        assert _sent(scraper) == [(method, url)]


class TestRemoveFromWatchlist:
    def test_sends_one_delete_with_the_id_in_the_path_only(self, api, scraper):
        assert api.remove_from_watchlist(CONTENT_ID) is None

        assert _sent(scraper) == [("DELETE", REMOVE_URL)]
        request = scraper.request.call_args.kwargs
        assert not request.get("data")
        assert not request.get("json")
        assert "content_id" not in request["params"]
        assert CONTENT_ID not in request["params"].values()

    @pytest.mark.parametrize("content_id", INVALID_CONTENT_IDS, ids=repr)
    def test_invalid_id_is_refused_before_any_request(self, api, scraper, content_id):
        api.account_data.expires = _expiry(EXPIRED)

        with pytest.raises(ValueError):
            api.remove_from_watchlist(content_id)

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("account_id", [None, ""])
    def test_empty_account_id_is_refused_before_any_request(self, api, scraper, account_id):
        api.account_data.expires = _expiry(EXPIRED)
        api.account_data.account_id = account_id

        with pytest.raises(ValueError):
            api.remove_from_watchlist(CONTENT_ID)

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("status_code", [200, 404])
    def test_error_answer_raises(self, api, scraper, status_code):
        scraper.request.return_value = _response({"error": "content.some_error"}, status_code)

        with pytest.raises(CrunchyrollError):
            api.remove_from_watchlist(CONTENT_ID)

    def test_empty_answer_with_error_status_is_no_success(self, api, scraper):
        scraper.request.return_value = _response(status_code=500)

        with pytest.raises((CrunchyrollError, LoginError)):
            api.remove_from_watchlist(CONTENT_ID)

    def test_expired_token_is_refreshed_first(self, api, scraper):
        api.account_data.expires = _expiry(EXPIRED)

        api.remove_from_watchlist(CONTENT_ID)

        api.auth_manager.refresh_session.assert_called_once_with()
        assert _sent(scraper) == [("DELETE", REMOVE_URL)]

    def test_retry_after_401_still_targets_the_url_with_the_id(self, api, scraper):
        scraper.request.side_effect = [_response({"message": "expired"}, 401), _response(status_code=204)]

        api.remove_from_watchlist(CONTENT_ID)

        api.auth_manager.refresh_session.assert_called_once_with()
        assert _sent(scraper) == [("DELETE", REMOVE_URL)] * 2


class TestAddToWatchlist:
    @pytest.mark.parametrize("answer", [None, {}, {"total": 1}], ids=repr)
    def test_sends_the_id_in_the_body_and_reports_added(self, api, answer_with, answer):
        recorder = answer_with(answer)

        assert api.add_to_watchlist(CONTENT_ID, "de-DE") is True

        assert len(recorder.requests) == 1
        request = recorder.requests[0]
        assert (request.method, request.url) == ("POST", ADD_URL)
        assert request.json_data == {"content_id": CONTENT_ID}
        assert request.params == {"locale": "de-DE", "preferred_audio_language": "ja-JP"}
        assert request.headers == {"Content-Type": "application/json"}
        assert not request.data
        assert request.auto_refresh is True

    @pytest.mark.parametrize(
        "answer", [{"error": ALREADY_EXISTS}, CrunchyrollError(f"[409] {ALREADY_EXISTS}")], ids=["answer", "exception"]
    )
    def test_existing_entry_is_reported_as_not_added(self, api, answer_with, answer):
        answer_with(answer)

        assert api.add_to_watchlist(CONTENT_ID, "de-DE") is False

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            pytest.param({"error": "content.some_error"}, CrunchyrollError, id="answer"),
            pytest.param(CrunchyrollError("[500] broken"), CrunchyrollError, id="exception"),
            pytest.param(LoginError("Not authenticated"), LoginError, id="login"),
        ],
    )
    def test_other_errors_raise(self, api, answer_with, answer, expected):
        answer_with(answer)

        with pytest.raises(expected):
            api.add_to_watchlist(CONTENT_ID, "de-DE")

    @pytest.mark.parametrize("content_id", INVALID_CONTENT_IDS, ids=repr)
    def test_invalid_id_is_refused_before_any_request(self, api, scraper, content_id):
        api.account_data.expires = _expiry(EXPIRED)

        with pytest.raises(ValueError):
            api.add_to_watchlist(content_id, "de-DE")

        _assert_nothing_happened(api, scraper)

    @pytest.mark.parametrize("account_id", [None, ""])
    def test_empty_account_id_is_refused_before_any_request(self, api, scraper, account_id):
        api.account_data.expires = _expiry(EXPIRED)
        api.account_data.account_id = account_id

        with pytest.raises(ValueError):
            api.add_to_watchlist(CONTENT_ID, "de-DE")

        _assert_nothing_happened(api, scraper)


class TestAddToQueue:
    """Behaviour the user sees when adding an entry through the context menu."""

    ADDON_NAME = "Crunchyroll Test"
    LOG_HINT = ("Crunchyroll Error", "Please check logs for details")

    @pytest.fixture
    def gui(self, monkeypatch):
        mock = MagicMock()
        monkeypatch.setattr(controller, "xbmcgui", mock)
        monkeypatch.setattr(addon_logging, "xbmcgui", mock)
        return mock

    @pytest.fixture
    def queue_ctx(self, api):
        args = SimpleNamespace(
            addon_name=self.ADDON_NAME,
            addon=SimpleNamespace(getLocalizedString=lambda string_id: f"String_{string_id}"),
            subtitle="de-DE",
            get_arg=lambda name, default=None: {"content_id": CONTENT_ID}.get(name, default),
        )
        return PluginContext(api=api, args=args, monitor=MagicMock())

    @staticmethod
    def _notifications(gui):
        return [call.args for call in gui.Dialog.return_value.notification.call_args_list]

    @pytest.mark.parametrize("answer", [None, {}, {"total": 1}], ids=repr)
    def test_added(self, queue_ctx, gui, answer_with, answer):
        recorder = answer_with(answer)

        assert controller.add_to_queue(queue_ctx) is True

        assert len(recorder.requests) == 1
        request = recorder.requests[0]
        assert (request.method, request.url) == ("POST", ADD_URL)
        assert request.json_data == {"content_id": CONTENT_ID}
        assert request.params == {"locale": "de-DE", "preferred_audio_language": "ja-JP"}
        assert request.headers == {"Content-Type": "application/json"}
        assert self._notifications(gui) == [(self.ADDON_NAME, "String_30071", gui.NOTIFICATION_INFO, 2, False)]

    @pytest.mark.parametrize(
        "answer", [{"error": ALREADY_EXISTS}, CrunchyrollError(f"[409] {ALREADY_EXISTS}")], ids=["answer", "exception"]
    )
    def test_already_there(self, queue_ctx, gui, answer_with, answer):
        answer_with(answer)

        assert controller.add_to_queue(queue_ctx) is False

        assert self._notifications(gui) == [
            (f"{self.ADDON_NAME} Error", "Item already in watchlist", gui.NOTIFICATION_ERROR, 3)
        ]

    @pytest.mark.parametrize(
        ("answer", "message"),
        [
            pytest.param({"error": "content.some_error"}, "Failed to add item to watchlist", id="error-answer"),
            pytest.param(CrunchyrollError("[500] broken"), "Failed to add item to watchlist", id="api-error"),
            pytest.param(
                LoginError("Not authenticated"), "Authentication failed - it's broken, Jim! :(", id="login-error"
            ),
            pytest.param(RuntimeError("boom"), "Failed to add item to watchlist", id="unexpected-error"),
        ],
    )
    def test_failure(self, queue_ctx, gui, answer_with, answer, message):
        answer_with(answer)

        assert controller.add_to_queue(queue_ctx) is False

        assert self._notifications(gui) == [
            (*self.LOG_HINT, gui.NOTIFICATION_ERROR, 5),
            (f"{self.ADDON_NAME} Error", message, gui.NOTIFICATION_ERROR, 3),
        ]


SCRAPER_ARGUMENTS = {"method", "url", "headers", "params", "data", "json", "timeout"}
PLAIN_HOST_URL = REMOVE_URL.replace("beta-api.crunchyroll.com", "example.invalid")


class TestDeleteNeverFollowsRedirects:
    """A followed redirect could send the DELETE on to the address that wipes the whole list."""

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("method", ["DELETE", "delete", "Delete"])
    def test_delete_through_the_scraper(self, api, scraper, request_method, method):
        getattr(api, request_method)(method=method, url=REMOVE_URL)

        scraper.request.assert_called_once()
        assert scraper.request.call_args.kwargs.get("allow_redirects") is False

    @pytest.mark.parametrize("method", ["DELETE", "delete", "Delete"])
    def test_delete_through_the_plain_session(self, api, scraper, method):
        api.make_unauthenticated_request(method, PLAIN_HOST_URL)

        scraper.request.assert_not_called()
        api.http.send.assert_called_once()
        assert api.http.send.call_args.kwargs.get("allow_redirects") is False

    @pytest.mark.parametrize("request_method", ["make_request", "make_scraper_request"])
    def test_retry_after_401(self, api, scraper, request_method):
        scraper.request.side_effect = [_response({"message": "expired"}, 401), _response(status_code=204)]
        arguments = {"auto_refresh": True} if request_method == "make_scraper_request" else {}

        getattr(api, request_method)(method="DELETE", url=REMOVE_URL, **arguments)

        assert [call.kwargs.get("allow_redirects") for call in scraper.request.call_args_list] == [False, False]

    @pytest.mark.parametrize("status_code", [301, 302, 307, 308])
    def test_redirect_answer_is_an_error_and_nothing_else_is_sent(self, api, scraper, status_code):
        redirect = _response(status_code=status_code)
        redirect.headers["Location"] = ADD_URL
        scraper.request.return_value = redirect

        with pytest.raises(CrunchyrollError):
            api.remove_from_watchlist(CONTENT_ID)

        assert _sent(scraper) == [("DELETE", REMOVE_URL)]
        api.http.send.assert_not_called()
        api.auth_manager.refresh_session.assert_not_called()

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("method", ["GET", "POST"])
    def test_other_methods_get_no_new_argument_through_the_scraper(self, api, scraper, request_method, method):
        getattr(api, request_method)(method=method, url=ADD_URL)

        scraper.request.assert_called_once()
        assert set(scraper.request.call_args.kwargs) == SCRAPER_ARGUMENTS

    @pytest.mark.parametrize("method", ["GET", "POST"])
    def test_other_methods_get_no_new_argument_through_the_plain_session(self, api, method):
        api.make_unauthenticated_request(method, PLAIN_HOST_URL)

        api.http.send.assert_called_once()
        assert api.http.send.call_args.kwargs == {}


class TestDeleteIsNotResentByTheScraper:
    """The bundled library answers some challenges by sending the request again to an address the server names."""

    @staticmethod
    def _watch(scraper):
        """Returns the values the attribute had at the moment of each request."""
        seen = []
        answers = []

        def request(**kwargs):
            seen.append(scraper.disableCloudflareV1)
            return answers.pop(0) if answers else _response()

        scraper.request.side_effect = request
        return seen, answers

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("method", ["DELETE", "delete", "Delete"])
    def test_disabled_when_the_delete_is_sent(self, api, scraper, request_method, method):
        scraper.disableCloudflareV1 = False
        seen, _ = self._watch(scraper)

        getattr(api, request_method)(method=method, url=REMOVE_URL)

        assert seen == [True]

    def test_disabled_for_both_requests_of_the_retry_after_401(self, api, scraper):
        scraper.disableCloudflareV1 = False
        seen, answers = self._watch(scraper)
        answers.extend([_response({"message": "expired"}, 401), _response(status_code=204)])

        api.remove_from_watchlist(CONTENT_ID)

        assert seen == [True, True]

    @pytest.mark.parametrize("request_method", REQUEST_METHODS)
    @pytest.mark.parametrize("method", ["GET", "POST"])
    def test_other_methods_leave_it_untouched(self, api, scraper, request_method, method):
        untouched = object()
        scraper.disableCloudflareV1 = untouched
        seen, _ = self._watch(scraper)

        getattr(api, request_method)(method=method, url=ADD_URL)

        assert seen == [untouched]
        assert scraper.disableCloudflareV1 is untouched


@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
@pytest.mark.parametrize("url", [REMOVE_URL, PLAIN_HOST_URL], ids=["scraper", "plain-session"])
def test_redirect_answer_to_an_unauthenticated_delete_is_an_error(api, scraper, url, status_code):
    redirect = _response(status_code=status_code)
    redirect.headers["Location"] = ADD_URL
    scraper.request.return_value = redirect
    api.http.send.return_value = redirect

    with pytest.raises(CrunchyrollError):
        api.make_unauthenticated_request("DELETE", url)

    assert scraper.request.call_count + api.http.send.call_count == 1
