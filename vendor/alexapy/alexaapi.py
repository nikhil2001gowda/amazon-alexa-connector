"""Python Package for controlling Alexa devices (echo dot, etc) programmatically.

SPDX-License-Identifier: Apache-2.0

API access.

For more details about this api, please refer to the documentation at
https://gitlab.com/keatontaylor/alexapy
"""

import asyncio
import contextlib
import datetime
import json
import logging
import math
import random
import time
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from json.decoder import JSONDecodeError
from types import NoneType
from typing import Any, ClassVar, Literal

import backoff
from aiohttp import ClientConnectionError, ClientResponse, ClientTimeout
from yarl import URL

from .alexalogin import AlexaLogin
from .const import (
    ALEXA_API_BASE,
    ALEXA_ENDPOINT_GROUP_ACI_PREFIX,
    DEFAULT_LOCALE,
    GQL_CREATE_DEVICE_GROUP,
    GQL_DELETE_DEVICE_GROUP,
    GQL_DEVICE_GROUPS,
    GQL_FORGET_ENDPOINT,
    GQL_MULTIROOM_SPACES,
    GQL_RENAME_DEVICE_GROUP,
    GQL_REPLACE_DEVICE_GROUP_MEMBERS,
    GQL_SET_ENDPOINT_ENABLEMENT,
    GQL_SET_ENDPOINT_FRIENDLY_NAME,
    GQL_SMARTHOME_QUERY,
    GQL_SMARTHOME_QUERY_LEGACY,
    LIST_ITEMS_PER_REQUEST,
    LIST_ITEMS_REQUEST_FAILED,
    LIST_MARKETPLACE_IDS,
    LOCALE_KEY,
    LOGIN_APP_VERSION,
    MULTIROOM_DEVICE_CLUSTER_TYPE,
    MULTIROOM_GROUP_DRAFT_ID,
    MULTIROOM_GROUP_MAX_MEMBERS,
    MULTIROOM_MUSIC_GROUP_TYPE,
    SKILLS_STORE_ACCEPT,
)
from .errors import (
    AlexapyConnectionError,
    AlexapyLoginCloseRequested,
    AlexapyLoginError,
    AlexapyTooManyRequestsError,
)
from .helpers import _catch_all_exceptions, get_json_value, hide_email, hide_serial
from .request import RequestProfile, send_request
from .smart_home_state import (
    ENDPOINT_FEATURES_QUERY,
    SET_ENDPOINT_FEATURES_MUTATION,
    endpoint_entity_ids,
    feature_states,
    mutation_acknowledged,
)

_LOGGER = logging.getLogger(__name__)
_ENDPOINT_STATE_BATCH_SIZE = 20
_ENDPOINT_STATE_TIMEOUT = 8.0
_EMPTY_ROUTINES_QUERY = """query {
  automations(input: {filter: {types: [ROUTINE]}, limit: 20, includeSourceCode: true}) {
    items { __typename }
    nextToken
  }
}"""


@dataclass(frozen=True)
class HistoryContinuation:
    """Opaque, in-memory RVH cursor bound to one login/session and query."""

    start_time: int
    end_time: int
    max_record_size: int
    _login: object = field(repr=False)
    _session: object = field(repr=False)
    _domain: str = field(repr=False)
    _account: str = field(repr=False)
    _token: str = field(repr=False)
    _seen: frozenset[str] = field(repr=False)


@dataclass(frozen=True)
class HistoryPage:
    """Normalized page: success has a cursor, exhausted is final, error is incomplete.

    Transport authentication/rate-limit exceptions and cancellation propagate.
    Cursors must not be persisted or logged and must be discarded on reload.
    """

    records: list[dict[str, Any]]
    status: Literal["success", "exhausted", "error"]
    continuation: HistoryContinuation | None = None
    error: str | None = None


def _min_expo_wait(min_wait: float):
    """Exponential backoff with a specified minimum wait time."""

    def f(*args, **kwargs):
        gen = backoff.expo(*args, **kwargs)
        while True:
            v = next(gen, None)
            # _LOGGER.debug("_min_expo_wait: next(gen) was %s", v)
            v = min_wait if v is None else max(min_wait, v)
            # _LOGGER.debug("_min_expo_wait: returning %s",v)
            yield v

    return f


@dataclass(frozen=True, repr=False)
class _CalendarEventKey:
    """Identify one calendar event; the default repr shows none of the values."""

    event_id: str
    calendar_id: str
    account_id: str


class AlexaAPI:
    """Class for accessing a specific Alexa device using rest API.

    Args:
    device (AlexaClient): Instance of an AlexaClient to access
    login (AlexaLogin): Successfully logged in AlexaLogin

    """

    devices: ClassVar[dict[str, Any]] = {}
    wake_words: ClassVar[dict[str, Any]] = {}
    _gql_legacy_accounts: ClassVar[set[str]] = set()
    _sequence_queue: ClassVar[dict[Any, list[dict[Any, Any]]]] = {}
    _sequence_lock: ClassVar[dict[Any, asyncio.Lock]] = {}
    # Group changes read the groups and write back, so the changes of one
    # account must not overlap, see _appliance_group_lock().
    _appliance_group_locks: ClassVar[dict[str, asyncio.Lock]] = {}

    def __init__(self, device, login: AlexaLogin):
        """Initialize Alexa device."""
        self._device = device
        self._login = login
        self._session = login.session
        self._url: str = "https://alexa." + login.url
        self._login._headers["Referer"] = f"{self._url}/spa/index.html"
        AlexaAPI._sequence_queue[self._login.email] = []
        AlexaAPI._sequence_lock[self._login.email] = asyncio.Lock()
        try:
            csrf = self._login._get_cookies_from_session()["csrf"]
            self._login._headers["csrf"] = csrf.value
        except KeyError as ex:
            _LOGGER.warning(
                (
                    "AlexaLogin session is missing required token: %s "
                    "This may result in authorization errors, please report if unable to login"  # noqa: E501
                ),
                ex,
            )

    def update_login(self, login: AlexaLogin) -> bool:
        """Update Login if it has changed.

        Args
            login (AlexaLogin): AlexaLogin to check

        Returns
            bool: True if change detected

        """
        if login != self._login or login.session != self._session:
            _LOGGER.debug(
                "%s: New Login %s detected; replacing %s",
                hide_email(login.email),
                login,
                self._login,
            )
            self._login = login
            self._session = login.session
            self._url: str = "https://alexa." + login.url
            self._login._headers["Referer"] = f"{self._url}/spa/index.html"
            try:
                csrf = self._login._get_cookies_from_session()["csrf"]
                self._login._headers["csrf"] = csrf.value
            except KeyError as ex:
                if login.status and login.status.get("login_successful"):
                    _LOGGER.warning(
                        (
                            "AlexaLogin session is missing required token: %s "
                            "This may result in authorization errors, please report"
                        ),
                        ex,
                    )
            return True
        return False

    @staticmethod
    async def _get_alexa_api_base(login: AlexaLogin) -> str:
        """Return the base URL for the Alexa REST API (e.g. https://na-api-alexa.amazon.com)."""
        # Cached?
        cached = getattr(login, "_alexa_api_url", None)
        if cached:
            _LOGGER.debug(
                "%s: Returning cached url: %s", hide_email(login.email), cached
            )
            return cached

        session = login.session
        if session.closed:
            raise AlexapyLoginError("Session is closed")

        # Try /api/endpoints on the web host, e.g. https://alexa.amazon.ca/api/endpoints
        # login.url is usually 'amazon.ca' or 'amazon.com'
        endpoints_url = URL(f"https://alexa.{login.url}/api/endpoints")

        try:
            resp = await send_request(
                session, "get", endpoints_url, login, RequestProfile.DISCOVERY
            )
            text = await resp.text()
            _LOGGER.debug(
                "%s: /api/endpoints GET %s returned %s:%s:%s",
                hide_email(login.email),
                endpoints_url,
                resp.status,
                resp.reason,
                resp.content_type,
            )
            if resp.status == 200:
                try:
                    data = json.loads(text)
                    api_url = (
                        data.get("websiteApiUrl") if isinstance(data, dict) else None
                    )
                    if isinstance(api_url, str) and api_url.rstrip("/"):
                        login._alexa_api_url = api_url.rstrip("/")
                        _LOGGER.debug(
                            "%s: Using websiteApiUrl from /api/endpoints: %s",
                            hide_email(login.email),
                            api_url,
                        )
                        return login._alexa_api_url
                    else:
                        _LOGGER.debug(
                            "%s: Unable to extract websiteApiUrl from /api/endpoints",
                            hide_email(login.email),
                        )
                except ValueError:
                    _LOGGER.debug(
                        "%s: /api/endpoints returned invalid JSON",
                        hide_email(login.email),
                    )
        except ClientConnectionError as exc:
            _LOGGER.debug(
                "%s: /api/endpoints connection error: %s",
                hide_email(login.email),
                exc,
            )

        # Fallback: use region-based default, then web host as last resort
        domain = getattr(login, "url", "")  # e.g. 'amazon.ca'
        suffix = domain.lower().removeprefix("amazon")
        api_base = ALEXA_API_BASE.get(suffix)
        if not api_base:
            api_base = f"https://alexa.{domain}"

        login._alexa_api_url = api_base.rstrip("/")
        _LOGGER.debug(
            "%s: Falling back to default alexa API base: %s",
            hide_email(login.email),
            login._alexa_api_url,
        )
        return login._alexa_api_url

    @classmethod
    async def _process_response(
        cls, response: ClientResponse, login: AlexaLogin
    ) -> ClientResponse | None:
        """Process a response from _request or static_request.

        Args:
            ClientResponse (response): Response from _request

        Returns:
            None | ClientResponse: Response from server
        """
        if login.stats:
            login.stats["api_calls"] += 1
            _LOGGER.debug("api_calls: %s", login.stats["api_calls"])
        if response.status == 401:
            if login.status:
                login.status["login_successful"] = False
            raise AlexapyLoginError(response.reason)
        if response.status == 429:
            raise AlexapyTooManyRequestsError(response.reason)
        if response.status >= 400:
            _LOGGER.debug("Returning None due to status: %s", response.status)
            return None
        return response

    @staticmethod
    async def _refresh_csrf_overrides(
        login: AlexaLogin, url: URL, headers: dict[str, str] | None
    ) -> dict[str, str] | None:
        """Rebuild endpoint-specific CSRF overrides after reauthentication."""
        if not headers:
            return headers

        refreshed = headers.copy()
        for name in headers:
            if name.lower() == "anti-csrftoken-a2z":
                token = await login.get_csrf_token()
            elif name.lower() == "x-amzn-csrf":
                cookies = login._get_cookies_from_session(url.host or "")
                cookie = cookies.get("ft-panda-csrf-token")
                token = cookie.value if cookie else None
            else:
                continue

            if token:
                refreshed[name] = token
            else:
                # Let the rebuilt session supply any current header value.
                refreshed.pop(name)

        return refreshed

    @backoff.on_exception(
        _min_expo_wait(random.uniform(0.5, 1.5)),
        (AlexapyTooManyRequestsError, AlexapyConnectionError, ClientConnectionError),
        max_time=90,
        max_tries=10,
        jitter=None,
        # factor = 2,
        logger=__name__,
    )
    async def _request(
        self,
        method: str,
        uri: str,
        data: dict[str, str] | None = None,
        query: dict[str, str | int] | None = None,
    ) -> ClientResponse | None:
        await self._login._refresh_session_if_expired()
        if method == "get":
            if query and not query.get("_"):
                query["_"] = math.floor(time.time() * 1000)
            elif query is None:
                query = {"_": math.floor(time.time() * 1000)}
        url: URL = URL(self._url + uri).update_query(query)
        _LOGGER.debug(
            "%s: Trying %s: %s : with uri: %s data %s query %s",
            hide_email(self._login.email),
            method,
            url,
            uri,
            data,
            query,
        )
        if self._login.close_requested:
            _LOGGER.debug(
                "%s: Login object has been asked to close; ignoring %s request to %s with %s %s",  # noqa: E501
                hide_email(self._login.email),
                method,
                uri,
                data,
                query,
            )
            raise AlexapyLoginCloseRequested()
        if self._login.status and not self._login.status.get("login_successful"):
            _LOGGER.debug(
                "%s:Login error detected; ignoring %s request to %s with %s %s",
                hide_email(self._login.email),
                method,
                uri,
                data,
                query,
            )
            raise AlexapyLoginError("Login error detected; not contacting API")
        if self._session and self._session.closed:
            raise AlexapyLoginError("Session is closed")
        response = await send_request(
            self._session, method, url, self._login, RequestProfile.WEB_API, data=data
        )
        _LOGGER.debug(
            "%s: %s: %s returned %s:%s:%s",
            hide_email(self._login.email),
            response.request_info.method,
            response.request_info.url,
            response.status,
            response.reason,
            response.content_type,
        )
        return await self._process_response(response, self._login)

    async def _post_request(
        self,
        uri: str,
        data: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> ClientResponse | None:
        return await self._request("post", uri, data, query)

    async def _put_request(
        self,
        uri: str,
        data: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> ClientResponse | None:
        return await self._request("put", uri, data, query)

    async def _get_request(
        self,
        uri: str,
        data: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> ClientResponse | None:
        return await self._request("get", uri, data, query)

    async def _del_request(
        self,
        uri: str,
        data: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> ClientResponse | None:
        return await self._request("delete", uri, data, query)

    @staticmethod
    def _is_signin_page(
        response: ClientResponse, method: str, profile: RequestProfile
    ) -> bool:
        """Detect Amazon's sign-in page before JSON parsing."""
        # Never replay a potentially completed write on a redirect.
        return (
            profile is RequestProfile.WEB_API
            and method == "get"
            and response.content_type == "text/html"
            and response.url.path.rstrip("/") == "/ap/signin"
        )

    @staticmethod
    async def _static_retry_delay(
        response: ClientResponse, login: AlexaLogin, method: str, url: URL
    ) -> float | None:
        """Log HTTP errors and calculate the delay if a throttle retry is needed."""
        if response.status < 400:
            return None
        try:
            body = await response.text()
        except Exception:
            body = "<unable to read body>"

        _LOGGER.debug(
            "HTTP static %s %s returned %s:%s; content_type=%s, body: %s",
            hide_email(login.email),
            response.request_info.url,
            response.status,
            response.reason,
            response.content_type,
            hide_serial(body),
        )

        if (
            response.status in (400, 429)
            and isinstance(body, str)
            and any(
                marker in body
                for marker in (
                    "Rate exceeded",
                    "ThrottlingException",
                    "Too many requests",
                )
            )
            and not getattr(login, "_rate_retry_inflight", False)
        ):
            # Choose a delay similar to alexa-remote.js.
            delay = random.uniform(10.0, 13.0)
            if "Too many requests" in body:
                delay += 20.0 + random.uniform(0.0, 30.0)
            _LOGGER.debug(
                "%s: Throttled (%s); retrying static %s %s once in %.1fs",
                hide_email(login.email),
                body,
                method,
                url,
                delay,
            )
            return delay
        return None

    @staticmethod
    @backoff.on_exception(
        _min_expo_wait(random.uniform(0.8, 1.8)),
        (AlexapyTooManyRequestsError, AlexapyConnectionError, ClientConnectionError),
        max_time=120,
        max_tries=10,
        jitter=None,
        # factor = 2,
        logger=__name__,
    )
    async def _static_request(
        method: str,
        login: AlexaLogin,
        uri: str,
        data: dict[str, Any] | Callable[[], dict[str, Any] | None] | None = None,
        additional_headers: dict[str, str] | None = None,
        query: dict[str, str | int] | None = None,
        sub_domain: str = "alexa",
        with_status: bool = False,
        use_discovered_api_base: bool = False,
    ) -> tuple[int, ClientResponse] | ClientResponse | None:
        await login._refresh_session_if_expired()
        session = login.session
        base_url = (
            await AlexaAPI._get_alexa_api_base(login)
            if use_discovered_api_base
            else "https://" + sub_domain + "." + login.url
        )
        url: URL = URL(base_url + uri).update_query(query)
        # _LOGGER.debug("%s: %s: Trying static %s: %s : with uri: %s data %s query %s",
        #                hide_email(login.email)
        #                method,
        #                url,
        #                uri,
        #                data,
        #                query,
        #            )
        if login.close_requested:
            _LOGGER.debug(
                "%s: Login object has been asked to close; ignoring %s request to %s with %s %s",  # noqa: E501
                hide_email(login.email),
                method,
                uri,
                data,
                query,
            )
            raise AlexapyLoginCloseRequested()
        if login.status and not login.status.get("login_successful"):
            _LOGGER.debug(
                "%s: Login error detected; ignoring %s request to %s with %s %s",
                hide_email(login.email),
                method,
                uri,
                data,
                query,
            )
            raise AlexapyLoginError("Login error detected; not contacting API")
        if session and session.closed:
            raise AlexapyLoginError("Session is closed")
        profile = (
            RequestProfile.WEB_API
            if sub_domain == "alexa" or use_discovered_api_base
            else RequestProfile.AUXILIARY_API
        )

        async def send() -> ClientResponse | None:
            # Rebuild time-sensitive payloads on every attempt.
            body = data() if callable(data) else data
            if callable(data) and body is None:
                return None
            return await send_request(
                login.session,
                method,
                url,
                login,
                profile,
                data=body,
                overrides=additional_headers,
            )

        response = await send()
        if response is None:
            return None
        _LOGGER.debug(
            "%s: static %s %s returned %s:%s:%s",
            hide_email(login.email),
            response.request_info.method,
            url,
            response.status,
            response.reason,
            response.content_type,
        )

        signin = AlexaAPI._is_signin_page(response, method, profile)
        if (response.status == 401 or signin) and await login.test_loggedin():
            response.release()
            additional_headers = await AlexaAPI._refresh_csrf_overrides(
                login, url, additional_headers
            )
            response = await send()
            if response is None:
                return None
            _LOGGER.debug(
                "Retried after login: %s: static %s: %s returned %s:%s:%s",
                hide_email(login.email),
                response.request_info.method,
                url,
                response.status,
                response.reason,
                response.content_type,
            )

            signin = AlexaAPI._is_signin_page(response, method, profile)

            if use_discovered_api_base and (response.status == 401 or signin):
                # The login was just verified, so only this API host rejects the
                # request. Report a failure without marking the whole login failed.
                _LOGGER.debug(
                    "%s: Discovered API host rejected a verified login",
                    hide_email(login.email),
                )
                response.release()
                return None

        if signin:
            response.release()
            login.status["login_successful"] = False
            raise AlexapyLoginError("Alexa API redirected to Amazon sign-in")

        delay = await AlexaAPI._static_retry_delay(response, login, method, url)
        if delay is not None:
            # Prevent concurrent mass retries on the same login.
            login._rate_retry_inflight = True
            try:
                await asyncio.sleep(delay)
                return await AlexaAPI._static_request(
                    method,
                    login,
                    uri,
                    data=data,
                    additional_headers=additional_headers,
                    query=query,
                    sub_domain=sub_domain,
                    with_status=with_status,
                    use_discovered_api_base=use_discovered_api_base,
                )
            finally:
                login._rate_retry_inflight = False

        # A 401 that survives the retry is a login failure, not a status.
        if with_status and response.status != 401:
            if login.stats:
                login.stats["api_calls"] += 1
            return response.status, response
        return await AlexaAPI._process_response(response, login)

    @_catch_all_exceptions
    async def run_behavior(
        self,
        node_data,
        queue_delay: float = 1.5,
    ) -> None:
        """Queue node_data for running a behavior in sequence.

        Amazon sequences and routines are based on node_data.

        Args:
            node_data (dict, list of dicts): The node_data to run.
            queue_delay (float, optional): The number of seconds to wait
                                          for commands to queue together.
                                          Defaults to 1.5.
                                          Must be positive.

        """
        sequence_json: dict[Any, Any] = {
            "@type": "com.amazon.alexa.behaviors.model.Sequence",
            "startNode": node_data,
        }
        if queue_delay is None:
            queue_delay = 1.5
        if queue_delay > 0:
            sequence_json["startNode"] = {
                "@type": "com.amazon.alexa.behaviors.model.SerialNode",
                "nodesToExecute": [],
            }
            async with AlexaAPI._sequence_lock[self._login.email]:
                if AlexaAPI._sequence_queue[self._login.email]:
                    last_node = AlexaAPI._sequence_queue[self._login.email][-1]
                    new_node = node_data
                    if node_data and isinstance(node_data, list):
                        new_node = node_data[0]
                    if (
                        last_node.get("operationPayload", {}).get("deviceSerialNumber")
                        and new_node.get("operationPayload", {}).get(
                            "deviceSerialNumber"
                        )
                    ) and last_node.get("operationPayload", {}).get(
                        "deviceSerialNumber"
                    ) != new_node.get("operationPayload", {}).get("deviceSerialNumber"):
                        _LOGGER.debug(
                            "%s: Creating Parallel node",
                            hide_email(self._login.email),
                        )
                        sequence_json["startNode"]["@type"] = (
                            "com.amazon.alexa.behaviors.model.ParallelNode"
                        )
                if isinstance(node_data, list):
                    AlexaAPI._sequence_queue[self._login.email].extend(node_data)
                else:
                    AlexaAPI._sequence_queue[self._login.email].append(node_data)
                items = len(AlexaAPI._sequence_queue[self._login.email])
                old_sequence: list[dict[Any, Any]] = AlexaAPI._sequence_queue[
                    self._login.email
                ]
            await asyncio.sleep(queue_delay)
            async with AlexaAPI._sequence_lock[self._login.email]:
                if (
                    items == len(AlexaAPI._sequence_queue[self._login.email])
                    and old_sequence == AlexaAPI._sequence_queue[self._login.email]
                ):
                    sequence_json["startNode"]["nodesToExecute"].extend(
                        AlexaAPI._sequence_queue[self._login.email]
                    )
                    AlexaAPI._sequence_queue[self._login.email] = []
                    _LOGGER.debug(
                        "%s: Creating sequence for %s items",
                        hide_email(self._login.email),
                        items,
                    )
                else:
                    _LOGGER.debug(
                        "%s: Queue changed while waiting %s seconds",
                        hide_email(self._login.email),
                        queue_delay,
                    )
                    return
        data = {
            "behaviorId": "PREVIEW",
            "sequenceJson": json.dumps(sequence_json),
            "status": "ENABLED",
        }
        _LOGGER.debug(
            "%s: Running behavior with data: %s",
            hide_email(self._login.email),
            json.dumps(data),
        )
        await self._post_request("/api/behaviors/preview", data=data)

    @_catch_all_exceptions
    async def send_sequence(
        self,
        sequence: str,
        customer_id: str | None = None,
        queue_delay: float = 1.5,
        extra: dict[Any, Any] | None = None,
        **kwargs,
    ) -> None:
        """Send sequence command.

        This allows some programmatic control of Echo device using the behaviors
        API and is the basis of play_music, send_announcement, and send_tts.

        Args:
            sequence (string): The Alexa sequence.  Supported list below.
            customer_id (string): CustomerId to use for authorization. When none
                                 specified this defaults to the logged in user. Used
                                 with households where others may have their own
                                 music.
            queue_delay (float, optional): The number of seconds to wait
                                        for commands to queue together.
                                        Defaults to 1.5.
                                        Must be positive.
            extra (Dict): Extra dictionary array; functionality undetermined
            **kwargs : Each named variable must match a recognized Amazon variable
                       within the operationPayload. Please see examples in
                       play_music, send_announcement, and send_tts.
                       Variables with value None are removed from the operationPayload.
                       Variables prefixed with ``root_`` will be added to the root node instead.

        Supported sequences::

            Alexa.Weather.Play
            Alexa.Traffic.Play
            Alexa.FlashBriefing.Play
            Alexa.GoodMorning.Play
            Alexa.GoodNight.Play
            Alexa.SingASong.Play
            Alexa.TellStory.Play
            Alexa.FunFact.Play
            Alexa.Joke.Play
            Alexa.CleanUp.Play
            Alexa.Music.PlaySearchPhrase
            Alexa.Calendar.PlayTomorrow
            Alexa.Calendar.PlayToday
            Alexa.Calendar.PlayNext
            https://github.com/custom-components/alexa_media_player/wiki#sequence-commands-versions--100

        """  # noqa: E501
        extra = extra or {}
        operation_payload = {
            "deviceType": self._device._device_type,
            "deviceSerialNumber": self._device.device_serial_number,
            "locale": (
                self._device._locale if self._device._locale else DEFAULT_LOCALE
            ),
            "customerId": (
                self._login.customer_id if customer_id is None else customer_id
            ),
        }
        root_node = {}
        if kwargs is not None:
            operation_payload.update(kwargs)
            for key, value in kwargs.items():
                if value is None:  # remove null keys
                    operation_payload.pop(key)
                elif isinstance(value, str) and value.startswith("root_"):
                    operation_payload.pop(key)
                    root_node[key] = value[5:]
            if kwargs.get("devices"):
                operation_payload.pop("deviceType")
                operation_payload.pop("deviceSerialNumber")
        node_data = {
            "@type": "com.amazon.alexa.behaviors.model.OpaquePayloadOperationNode",
            "type": sequence,
            "operationPayload": operation_payload,
        }
        node_data.update(root_node)
        await self.run_behavior(node_data, queue_delay=queue_delay)


    @_catch_all_exceptions
    async def run_custom(
        self,
        text: str,
        customer_id: str | None = None,
        queue_delay: float = 0,
        extra: dict[Any, Any] | None = None,
    ) -> None:
        """Run Alexa skill.

        This allows running exactly what you can say to alexa.

        Args:
            text (string): The full text you want alexa to execute.
            customer_id (string): CustomerId to use for authorization. When none
                             specified this defaults to the logged in user. Used
                             with households where others may have their own
                             music.
            queue_delay (float, optional): The number of seconds to wait
                                        for commands to queue together.
                                        Defaults to 1.5.
                                        Must be positive.
            extra (Dict): Extra dictionary array; functionality undetermined

        """
        extra = extra or {}
        await self.send_sequence(
            "Alexa.TextCommand",
            skillId="amzn1.ask.1p.tellalexa",
            text=text,
            queue_delay=queue_delay,
        )

    @_catch_all_exceptions
    async def run_routine(
        self,
        utterance: str,
        customer_id: str | None = None,
        queue_delay: float = 1.5,
    ) -> None:
        """Run Alexa automation routine.

        This allows running of defined Alexa automation routines.

        Args:
            utterance (string):
                The Alexa routine name or its voice utterance to run the routine.
            customer_id (string):
                CustomerId to use for authorization.
                When none specified this defaults to the logged in user.
                Used with households where others may have their own music.
            queue_delay (float, optional):
                The number of seconds to wait for commands to queue together.
                Defaults to 1.5.
                Must be positive.

        """

        def _populate_device_info(node) -> None:
            """Walk node structure and replace ALEXA_CURRENT_* placeholders."""
            if node is None:
                return

            if isinstance(node, list):
                for item in node:
                    _populate_device_info(item)
                return

            if not isinstance(node, dict):
                return

            if node.get("deviceType") == "ALEXA_CURRENT_DEVICE_TYPE":
                node["deviceType"] = self._device._device_type
            if node.get("deviceSerialNumber") == "ALEXA_CURRENT_DSN":
                node["deviceSerialNumber"] = self._device.device_serial_number
            if node.get("locale") == "ALEXA_CURRENT_LOCALE":
                node["locale"] = self._device._locale or DEFAULT_LOCALE

            for v in node.values():
                if isinstance(v, (dict, list)):
                    _populate_device_info(v)

        # Fetch automations (routines)
        if not (automations := await AlexaAPI.get_automations(self._login)):
            return

        utterance_cf = utterance.casefold()
        automation_id = None
        sequence = None

        for automation in automations:
            if not isinstance(automation, dict):
                continue

            # 1) Name match first (covers device-trigger routines)
            if (
                isinstance(name := automation.get("name"), str)
                and name.casefold() == utterance_cf
            ):
                automation_id = automation.get("automationId")
                seq = automation.get("sequence")
                sequence = seq if isinstance(seq, dict) else None
                break

            # 2) Fallback: spoken utterance match (CustomUtterance only)
            if not (
                isinstance(triggers := automation.get("triggers"), list)
                and triggers
                and isinstance(triggers[0], dict)
                and triggers[0].get("type") == "CustomUtterance"
                and isinstance(payload := triggers[0].get("payload"), dict)
            ):
                continue

            if (
                isinstance(u := payload.get("utterance"), str)
                and u.casefold() == utterance_cf
            ) or (
                isinstance(utterances := payload.get("utterances"), list)
                and any(
                    isinstance(x, str) and x.casefold() == utterance_cf
                    for x in utterances
                )
            ):
                automation_id = automation.get("automationId")
                seq = automation.get("sequence")
                sequence = seq if isinstance(seq, dict) else None
                break

        if automation_id is None or sequence is None:
            _LOGGER.debug(
                "%s: No routine found for %s",
                hide_email(self._login.email),
                utterance,
            )
            return

        if not isinstance(start_node := sequence.get("startNode"), dict):
            _LOGGER.debug(
                "%s: Routine %s found for %s, but sequence.startNode is "
                "missing/invalid",
                hide_email(self._login.email),
                automation_id,
                utterance,
            )
            return

        _populate_device_info(start_node)

        nodes = start_node.get("nodesToExecute")
        await self.run_behavior(
            nodes if isinstance(nodes, list) else start_node,
            queue_delay=queue_delay,
        )



    @_catch_all_exceptions
    async def stop(
        self,
        customer_id: str | None = None,
        queue_delay: float = 1.5,
        all_devices: bool = False,
    ) -> None:
        """Stop device playback.

        Keyword Arguments:
            customer_id {str} -- CustomerId issuing command (default: {None})
            queue_delay {float} -- The number of seconds to wait
                                   for commands to queue together.
                                   Must be positive.
                                   (default: {1.5})
            all_devices {bool} -- Whether all devices should be stopped (default: {False})

        """  # noqa: E501
        kwargs = {}

        if all_devices:
            kwargs["devices"] = (
                {
                    "deviceType": "ALEXA_ALL_DEVICE_TYPE",
                    "deviceSerialNumber": "ALEXA_ALL_DSN",
                },
            )
        else:
            kwargs["devices"] = [
                {
                    "deviceSerialNumber": self._device.device_serial_number,
                    "deviceType": self._device._device_type,
                },
            ]

        await self.send_sequence(
            "Alexa.DeviceControls.Stop",
            skillId="amzn1.ask.1p.alexadevicecontrols",
            customer_id=self._login.customer_id if customer_id is None else customer_id,
            queue_delay=queue_delay,
            **kwargs,
        )

    def process_targets(self, targets: list[str] | None = None) -> list[dict[str, str]]:
        """Process targets list to generate list of devices.

        Keyword Arguments
            targets {Optional[List[str]]} -- List of serial numbers
                (default: {[]})

        Returns
            List[Dict[str, str] -- List of device dicts

        """
        targets = targets or []
        devices = []
        if self._device._device_family == "WHA":
            # Build group of devices based off _cluster_members
            for dev in AlexaAPI.devices[self._login.email]:
                if dev["serialNumber"] in self._device._cluster_members:
                    devices.append(
                        {
                            "deviceSerialNumber": dev["serialNumber"],
                            "deviceTypeId": dev["deviceType"],
                        }
                    )
        elif targets and isinstance(targets, list):
            for dev in AlexaAPI.devices[self._login.email]:
                if dev["serialNumber"] in targets or dev["accountName"] in targets:
                    devices.append(
                        {
                            "deviceSerialNumber": dev["serialNumber"],
                            "deviceTypeId": dev["deviceType"],
                        }
                    )
        else:
            devices.append(
                {
                    "deviceSerialNumber": self._device.device_serial_number,
                    "deviceTypeId": self._device._device_type,
                }
            )
        return devices

    @_catch_all_exceptions
    async def send_tts(
        self,
        message: str,
        customer_id: str | None = None,
        targets: list[str] | None = None,
        queue_delay: float = 1.5,
    ) -> None:
        """Send message for TTS at speaker.

        This is the old method which used Alexa Simon Says which did not work
        for WHA. This will not beep prior to sending. send_announcement
        should be used instead.

        Args:
            message (string): The message to speak. For canned messages, the message
                                must start with `alexa.cannedtts.speak` as discovered
                                in the routines.
            customer_id (string): CustomerId to use for authorization. When none
                                 specified this defaults to the logged in user. Used
                                 with households where others may have their own
                                 music.
            targets (list(string)): WARNING: This is currently non functional due
                                    to Alexa's API and is only included for future
                                    proofing.
                                    List of serialNumber or accountName to send the
                                    tts to. Only those in this AlexaAPI
                                    account will be searched. If None, announce
                                    will be self.
            queue_delay (float, optional): The number of seconds to wait
                                              for commands to queue together.
                                              Defaults to 1.5.
                                              Must be positive.

        """
        if message.startswith("alexa.cannedtts.speak"):
            await self.send_sequence(
                "Alexa.CannedTts.Speak",
                customer_id=(
                    self._login.customer_id if customer_id is None else customer_id
                ),
                cannedTtsStringId=message,
                skillId="amzn1.ask.1p.saysomething",
                queue_delay=queue_delay,
            )
        else:
            target = {
                "customerId": (
                    self._login.customer_id if customer_id is None else customer_id
                ),
                "devices": self.process_targets(targets),
            }
            await self.send_sequence(
                "Alexa.Speak",
                customer_id=(
                    self._login.customer_id if customer_id is None else customer_id
                ),
                textToSpeak=message,
                target=target,
                skillId="amzn1.ask.1p.saysomething",
                queue_delay=queue_delay,
            )

    @_catch_all_exceptions
    async def send_announcement(
        self,
        message: str,
        method: str = "all",
        title: str = "Announcement",
        customer_id: str | None = None,
        targets: list[str] | None = None,
        queue_delay: float = 1.5,
        extra: dict[Any, Any] | None = None,
        *,
        display_body: str | None = None,
        all_devices: bool = False,
    ) -> None:
        """Send announcement to Alexa devices.

        This uses the AlexaAnnouncement and allows visual display on the Show.
        It will beep prior to speaking.

        Args:
            message (string): The message to speak or display.
            method (string): speak, show, or all
            title (string): title to display on Echo show
            customer_id (string): CustomerId to use for authorization. When none
                                 specified this defaults to the logged in user. Used
                                 with households where others may have their own
                                 music.
            targets (list(string)): List of serialNumber or accountName to send the
                                    announcement to. Only those in this AlexaAPI
                                    account will be searched. If None, announce
                                    will be self.
            queue_delay (float, optional): The number of seconds to wait
                                            for commands to queue together.
                                            Defaults to 1.5.
                                            Must be positive.
            extra (Dict): Extra dictionary array; functionality undetermined
            display_body (str, optional): Text to display instead of message.
                                          None uses message; an empty string is
                                          preserved. Ignored in speak-only mode.
            all_devices (bool): Target all announcement-enabled devices in the
                                account. Cannot be combined with explicit targets.

        """
        if all_devices and targets is not None:
            raise ValueError("all_devices cannot be combined with targets")
        extra = extra or {}
        display = (
            {"title": "", "body": ""}
            if method.lower() == "speak"
            else {
                "title": title,
                "body": message if display_body is None else display_body,
            }
        )
        speak = (
            {"type": "text", "value": ""}
            if method.lower() == "show"
            else {"type": "text", "value": message}
        )
        content = [
            {
                "locale": (
                    self._device._locale if self._device._locale else DEFAULT_LOCALE
                ),
                "display": display,
                "speak": speak,
            }
        ]
        target: dict[str, Any] = {
            "customerId": (
                self._login.customer_id if customer_id is None else customer_id
            ),
        }
        device_overrides: dict[str, Any] = {}
        if all_devices:
            # The routine editor represents All Devices by omitting target.devices.
            device_overrides = {"deviceType": None, "deviceSerialNumber": None}
        else:
            target["devices"] = self.process_targets(targets)
        await self.send_sequence(
            "AlexaAnnouncement",
            customer_id=self._login.customer_id if customer_id is None else customer_id,
            expireAfter="PT5S",
            content=content,
            target=target,
            skillId="amzn1.ask.1p.routines.messaging",
            queue_delay=queue_delay,
            **device_overrides,
        )










    @_catch_all_exceptions
    async def set_volume(
        self,
        volume: float,
        customer_id: str | None = None,
        queue_delay: float = 1.5,
    ) -> None:
        """Set volume.

        Args:
            volume (float): The volume between 0 and 1.
            customer_id (string): CustomerId to use for sending. When none
                                  specified this defaults to the logged in user.
            queue_delay (float, optional): The number of seconds to wait
                                            for commands to queue together.
                                            Defaults to 1.5.
                                            Must be positive.

        """
        await self.send_sequence(
            "Alexa.DeviceControls.Volume",
            customer_id=(
                self._login.customer_id if customer_id is None else customer_id
            ),
            value=volume * 100,
            queue_delay=queue_delay,
        )









    @staticmethod
    @_catch_all_exceptions
    async def get_devices(login: AlexaLogin) -> list[dict[str, Any]] | None:
        """Identify all Alexa devices."""
        response = await AlexaAPI._static_request(
            "get", login, "/api/devices-v2/device", query=None
        )
        devices, *_ = await get_json_value(response, "devices", list)

        if devices is not None:
            AlexaAPI.devices[login.email] = devices
            return devices

        if login.email in AlexaAPI.devices:
            _LOGGER.debug(
                "%s: Using cached device list because device API returned no data",
                hide_email(login.email),
            )
            return AlexaAPI.devices[login.email]

        _LOGGER.warning(
            "%s: Device API returned no data and no cached device list is available",
            hide_email(login.email),
        )
        AlexaAPI.devices[login.email] = []
        return AlexaAPI.devices[login.email]



























    @staticmethod
    @_catch_all_exceptions
    async def get_automations(  # noqa: PLR0911
        login: AlexaLogin, items: int = 1000
    ) -> list[dict[str, Any]] | None:
        """Identify automations, independently confirming empty amazon.de reads.

        An empty successful REST body alone does not establish that no routines
        exist. Only an explicit, complete empty GraphQL result confirms absence.
        Other regions and nonempty REST responses never use this fallback.
        Authentication/transport failures and caller cancellation still propagate.
        """
        response = await AlexaAPI._static_request(
            "get", login, "/api/behaviors/v2/automations", query={"limit": items}
        )
        if response is None or response.status != 200:
            response_json, *_ = await get_json_value(response, None, list)
            return response_json
        try:
            body = await response.text()
            if body.strip():
                routines = json.loads(body)
                return routines if isinstance(routines, list) else None
        except ValueError:
            # UnicodeDecodeError is a ValueError, as is malformed JSON.
            return None

        if login.url != "amazon.de":
            return None
        confirmation = await AlexaAPI._static_request(
            "post",
            login,
            "/nexus/v1/graphql",
            data={"query": _EMPTY_ROUTINES_QUERY},
            additional_headers={
                "Accept": "application/json",
                "Accept-Language": "de-DE",
            },
        )
        if confirmation is None or confirmation.status != 200:
            return None
        try:
            payload = json.loads(await confirmation.text())
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        errors = payload.get("errors", [])
        if not isinstance(errors, list) or errors:
            return None
        data = payload.get("data")
        result = data.get("automations") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            return None
        if (
            result.get("items") == []
            and "nextToken" in result
            and result["nextToken"] is None
        ):
            return []
        return None









































































































