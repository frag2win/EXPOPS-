"""Minimal asynchronous client for verified Flagsmith Management API reads."""

import asyncio
import ipaddress
import json
import re
import time
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

from app.integrations.flagsmith.exceptions import (
    FlagsmithAuthenticationError,
    FlagsmithConfigurationError,
    FlagsmithInvalidResponseError,
    FlagsmithNotFoundError,
    FlagsmithPermissionError,
    FlagsmithRateLimitError,
    FlagsmithUnavailableError,
)

MAX_PAGINATION_PAGES = 100
MAX_PAGINATION_RESULTS = 10_000
MAX_PAGINATION_DURATION_SECONDS = 30.0
MAX_PAGINATION_LINK_LENGTH = 2_048
MAX_PAGINATION_RESPONSE_BYTES = 8 * 1024 * 1024
PAGINATION_STREAM_CHUNK_BYTES = 64 * 1024
MAX_PATH_DECODE_PASSES = 8
_MALFORMED_PERCENT_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_ENCODED_PATH_SEPARATOR = re.compile(r"%(?:2f|5c)", re.IGNORECASE)


def _validate_pagination_path(path: str, *, require_api_prefix: bool) -> None:
    current = path
    for _ in range(MAX_PATH_DECODE_PASSES):
        if (
            _MALFORMED_PERCENT_ESCAPE.search(current)
            or _ENCODED_PATH_SEPARATOR.search(current)
            or "\\" in current
            or any(
                char.isspace() or ord(char) < 32 or ord(char) == 127
                for char in current
            )
        ):
            raise FlagsmithInvalidResponseError(
                "Flagsmith pagination returned an unsafe next link"
            )
        segments = current.split("/")
        if any(segment in {".", ".."} for segment in segments):
            raise FlagsmithInvalidResponseError(
                "Flagsmith pagination returned an unsafe next link"
            )
        if current == unquote(current, encoding="utf-8", errors="strict"):
            break
        current = unquote(current, encoding="utf-8", errors="strict")
    else:
        raise FlagsmithInvalidResponseError(
            "Flagsmith pagination returned an unsafe next link"
        )

    segments = current.split("/")
    if any(segment in {".", ".."} for segment in segments):
        raise FlagsmithInvalidResponseError(
            "Flagsmith pagination returned an unsafe next link"
        )
    if current.startswith("/") and any(
        not segment for segment in segments[1:-1]
    ):
        raise FlagsmithInvalidResponseError(
            "Flagsmith pagination returned an unsafe next link"
        )
    if require_api_prefix and not current.startswith("/api/v1/"):
        raise FlagsmithInvalidResponseError(
            "Flagsmith pagination returned an unsafe next link"
        )


def _origin_key(parsed) -> tuple[str, str, int] | None:
    scheme = parsed.scheme.casefold()
    hostname = parsed.hostname
    if (
        scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.netloc.endswith(":")
        or "@" in parsed.netloc
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    try:
        port = parsed.port
        try:
            host = ipaddress.ip_address(hostname).compressed.split("%", 1)[0]
        except ValueError:
            host = hostname.encode("idna").decode("ascii").casefold()
    except (UnicodeError, ValueError):
        return None
    if port is not None and not 1 <= port <= 65535:
        return None
    return scheme, host, port or (443 if scheme == "https" else 80)


def _pagination_target(
    base_url: str,
    link: str,
    expected_origin: tuple[str, str, int],
) -> tuple[str, tuple[str, str]]:
    if (
        not link
        or len(link) > MAX_PAGINATION_LINK_LENGTH
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in link)
        or "#" in link
        or _MALFORMED_PERCENT_ESCAPE.search(link)
    ):
        raise FlagsmithInvalidResponseError("Flagsmith pagination returned an unsafe next link")
    try:
        link_parts = urlsplit(link)
        if link_parts.path:
            _validate_pagination_path(link_parts.path, require_api_prefix=False)
        target = urljoin(base_url.rstrip("/") + "/", link)
        parsed = urlsplit(target)
        target_origin = _origin_key(parsed)
        _validate_pagination_path(parsed.path, require_api_prefix=True)
    except (UnicodeError, ValueError):
        raise FlagsmithInvalidResponseError(
            "Flagsmith pagination returned an unsafe next link"
        ) from None
    if target_origin != expected_origin:
        raise FlagsmithInvalidResponseError("Flagsmith pagination returned an unsafe next link")
    request_path = parsed.path + ("?" + parsed.query if parsed.query else "")
    return request_path, (parsed.path, parsed.query)


class FlagsmithClient:
    """Authenticated HTTP client; credentials and transport details stay private."""

    def __init__(self, base_url: str, api_key: str | None, timeout: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key.strip() if api_key else ""
        self.timeout = timeout
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def _client(self) -> httpx.AsyncClient:
        if not self.configured:
            raise FlagsmithConfigurationError("Flagsmith API credentials are not configured")
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Authorization": f"Api-Key {self._api_key}", "Accept": "application/json"},
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=False,
            transport=self._transport,
        )

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status = response.status_code
        if status in (401, 403):
            if status == 401:
                raise FlagsmithAuthenticationError("Flagsmith rejected the configured credential")
            raise FlagsmithPermissionError("Flagsmith denied access to the requested resource")
        if status == 404:
            raise FlagsmithNotFoundError("The requested Flagsmith resource was not found")
        if status == 429:
            raise FlagsmithRateLimitError("Flagsmith rate limit was reached")
        if status >= 500:
            raise FlagsmithUnavailableError("Flagsmith is temporarily unavailable")
        if status >= 400:
            raise FlagsmithInvalidResponseError("Flagsmith rejected the read request")

    async def get_json(
        self,
        path: str,
        *,
        max_response_bytes: int | None = None,
    ) -> object:
        """Fetch JSON from a fixed, internally constructed relative API path."""
        if path.startswith(("http://", "https://")) or ".." in path.split("/"):
            raise ValueError("Only fixed relative Flagsmith API paths are allowed")
        try:
            async with self._client() as client:
                if max_response_bytes is None:
                    response = await client.get(path)
                    response_bytes = None
                else:
                    body = bytearray()
                    stream_chunk_size = min(
                        PAGINATION_STREAM_CHUNK_BYTES,
                        max_response_bytes + 1,
                    )
                    async with client.stream(
                        "GET",
                        path,
                        headers={"Accept-Encoding": "identity"},
                    ) as response:
                        self._raise_for_status(response)
                        content_encoding = response.headers.get(
                            "content-encoding",
                            "identity",
                        ).strip().casefold()
                        if content_encoding not in {"", "identity"}:
                            raise FlagsmithInvalidResponseError(
                                "Flagsmith pagination returned an unsupported content encoding"
                            )
                        async for chunk in response.aiter_bytes(
                            chunk_size=stream_chunk_size,
                        ):
                            if len(body) + len(chunk) > max_response_bytes:
                                raise FlagsmithInvalidResponseError(
                                    "Flagsmith pagination response exceeded the byte limit"
                                )
                            body.extend(chunk)
                    response_bytes = bytes(body)
        except httpx.TimeoutException as exc:
            raise FlagsmithUnavailableError("Flagsmith request timed out") from exc
        except httpx.RequestError as exc:
            raise FlagsmithUnavailableError("Could not connect to Flagsmith") from exc
        try:
            if response_bytes is None:
                self._raise_for_status(response)
                return response.json()
            return json.loads(response_bytes)
        except ValueError as exc:
            raise FlagsmithInvalidResponseError("Flagsmith returned invalid JSON") from exc

    async def get_all(self, path: str) -> list[object]:
        """Read every page, accepting the API's array or paginated response form."""
        items: list[object] = []
        next_url: str | None = path
        try:
            origin = _origin_key(urlsplit(self.base_url))
        except ValueError:
            origin = None
        if origin is None:
            raise FlagsmithInvalidResponseError(
                "Flagsmith pagination has an invalid configured origin"
            )
        visited: set[tuple[str, str]] = set()
        page_count = 0
        deadline = time.monotonic() + MAX_PAGINATION_DURATION_SECONDS
        while next_url:
            request_path, visit_key = _pagination_target(self.base_url, next_url, origin)
            if visit_key in visited:
                raise FlagsmithInvalidResponseError("Flagsmith pagination cycle detected")
            if page_count >= MAX_PAGINATION_PAGES:
                raise FlagsmithInvalidResponseError("Flagsmith pagination exceeded the page limit")
            visited.add(visit_key)
            page_count += 1

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FlagsmithUnavailableError("Flagsmith pagination exceeded its time budget")
            try:
                payload = await asyncio.wait_for(
                    self.get_json(
                        request_path,
                        max_response_bytes=MAX_PAGINATION_RESPONSE_BYTES,
                    ),
                    timeout=remaining,
                )
            except TimeoutError:
                raise FlagsmithUnavailableError(
                    "Flagsmith pagination exceeded its time budget"
                ) from None
            if time.monotonic() >= deadline:
                raise FlagsmithUnavailableError(
                    "Flagsmith pagination exceeded its time budget"
                )

            if isinstance(payload, list):
                if len(items) + len(payload) > MAX_PAGINATION_RESULTS:
                    raise FlagsmithInvalidResponseError(
                        "Flagsmith pagination exceeded the result limit"
                    )
                items.extend(payload)
                next_url = None
            elif isinstance(payload, dict) and isinstance(payload.get("results"), list):
                results = payload["results"]
                if len(items) + len(results) > MAX_PAGINATION_RESULTS:
                    raise FlagsmithInvalidResponseError(
                        "Flagsmith pagination exceeded the result limit"
                    )
                items.extend(results)
                next_link = payload.get("next")
                if next_link is None or next_link == "":
                    next_url = None
                elif isinstance(next_link, str):
                    next_url = next_link
                else:
                    raise FlagsmithInvalidResponseError(
                        "Flagsmith returned an unexpected list response"
                    )
            else:
                raise FlagsmithInvalidResponseError("Flagsmith returned an unexpected list response")
        if time.monotonic() >= deadline:
            raise FlagsmithUnavailableError(
                "Flagsmith pagination exceeded its time budget"
            )
        return items

    @staticmethod
    def path_segment(value: str) -> str:
        """Encode an upstream identifier as a single URL path segment."""
        return quote(value, safe="")

    async def close(self) -> None:
        """Stateless client; provided for adapter lifecycle symmetry."""
        return None
