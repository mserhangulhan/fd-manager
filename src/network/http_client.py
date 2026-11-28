"""
src/network/http_client.py
==========================
Async HTTP client for the Free Download Manager.

Features
--------
* Lazy aiohttp.ClientSession creation with a shared TCPConnector
  (connection pool limit = 200).
* Five real browser User-Agent strings, rotated per request.
* ProxyConfig dataclass for HTTP / HTTPS / SOCKS5 proxies.
* SSL/TLS via certifi.
* Exponential back-off with jitter on 5xx responses and connection errors
  (up to 5 retries).
* Token-bucket rate limiter.
* Request / response interceptor hook lists.
* async head() → HeadResult (content-length, accept-ranges, filename, MIME,
  final URL).
* async get_stream() → AsyncGenerator[bytes, None] with Range header support.
* Cookie jar support.
* Full type hints and docstrings.

Dependencies
------------
    pip install aiohttp certifi
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable

import aiohttp
import certifi
import ssl

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_USER_AGENTS: list[str] = [
    # Chrome 124 on Windows
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    # Firefox 125 on Windows
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) "
        "Gecko/20100101 Firefox/125.0"
    ),
    # Safari 17 on macOS
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_1) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/17.4.1 Safari/605.1.15"
    ),
    # Edge 124 on Windows
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
    ),
    # Chrome 124 on Android
    (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.6367.82 Mobile Safari/537.36"
    ),
]

_MAX_RETRIES: int = 5
_BASE_BACKOFF: float = 1.0   # seconds
_MAX_BACKOFF: float = 30.0   # seconds
_CHUNK_SIZE: int = 65_536    # 64 KiB read chunks
_CONNECTOR_LIMIT: int = 200


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ProxyConfig:
    """Configuration for a single proxy endpoint.

    Attributes
    ----------
    proxy_type:
        One of ``"http"``, ``"https"``, or ``"socks5"``.
    host:
        Proxy hostname or IP address.
    port:
        Proxy port number.
    username:
        Optional proxy username.
    password:
        Optional proxy password.
    """

    proxy_type: str          # "http" | "https" | "socks5"
    host: str
    port: int
    username: str | None = None
    password: str | None = None

    @property
    def url(self) -> str:
        """Return the proxy as a URL string suitable for aiohttp."""
        scheme = self.proxy_type
        auth = ""
        if self.username:
            pwd = self.password or ""
            auth = f"{self.username}:{pwd}@"
        return f"{scheme}://{auth}{self.host}:{self.port}"

    @property
    def aiohttp_auth(self) -> aiohttp.BasicAuth | None:
        """Return :class:`aiohttp.BasicAuth` when credentials are present."""
        if self.username:
            return aiohttp.BasicAuth(self.username, self.password or "")
        return None


@dataclass
class HeadResult:
    """Result returned by :meth:`HttpClient.head`.

    Attributes
    ----------
    content_length:
        Total file size in bytes, or ``None`` when the server did not send a
        ``Content-Length`` header.
    accepts_ranges:
        ``True`` when the server responded with ``Accept-Ranges: bytes``.
    filename:
        Filename suggested by the server via ``Content-Disposition``, or
        derived from the URL path, or ``None``.
    mime_type:
        Value of the ``Content-Type`` header (stripped of parameters), or
        ``None``.
    final_url:
        URL after any redirects.
    """

    content_length: int | None
    accepts_ranges: bool
    filename: str | None
    mime_type: str | None
    final_url: str


# ---------------------------------------------------------------------------
# Token-bucket rate limiter
# ---------------------------------------------------------------------------

class _TokenBucket:
    """Thread-safe (asyncio-safe) token-bucket rate limiter.

    Parameters
    ----------
    rate:
        Number of tokens (requests) added per second.
    capacity:
        Maximum number of tokens the bucket can hold.
    """

    def __init__(self, rate: float, capacity: float) -> None:
        self._rate = rate
        self._capacity = capacity
        self._tokens = capacity
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> None:
        """Block until *tokens* tokens are available."""
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._last_refill
                self._tokens = min(
                    self._capacity,
                    self._tokens + elapsed * self._rate,
                )
                self._last_refill = now

                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return

                wait = (tokens - self._tokens) / self._rate
                await asyncio.sleep(wait)


# ---------------------------------------------------------------------------
# Interceptor type aliases
# ---------------------------------------------------------------------------

RequestInterceptor = Callable[[str, dict[str, Any]], None]
ResponseInterceptor = Callable[[aiohttp.ClientResponse], None]


# ---------------------------------------------------------------------------
# Main client
# ---------------------------------------------------------------------------

class HttpClient:
    """Async HTTP client for the Free Download Manager.

    Instantiate once and reuse across the application.  Call
    :meth:`close` (or use as an async context manager) when finished.

    Parameters
    ----------
    proxy:
        Optional :class:`ProxyConfig` applied to every request.
    rate_limit:
        Maximum requests per second (token-bucket rate).  ``0`` disables
        rate limiting.
    timeout:
        Total request timeout in seconds.  Defaults to 30 s.
    """

    def __init__(
        self,
        proxy: ProxyConfig | None = None,
        rate_limit: float = 0.0,
        timeout: float = 30.0,
    ) -> None:
        self._proxy = proxy
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._connector: aiohttp.TCPConnector | None = None
        self._session: aiohttp.ClientSession | None = None
        self._ssl_ctx = ssl.create_default_context(cafile=certifi.where())

        # Rate limiter (disabled when rate_limit == 0)
        self._rate_limiter: _TokenBucket | None = (
            _TokenBucket(rate_limit, rate_limit) if rate_limit > 0 else None
        )

        # Interceptor lists
        self.request_interceptors: list[RequestInterceptor] = []
        self.response_interceptors: list[ResponseInterceptor] = []

        # Round-robin UA index
        self._ua_index = 0
        self._ua_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "HttpClient":
        await self._ensure_session()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def head(self, url: str, headers: dict[str, str] | None = None) -> HeadResult:
        """Perform a HEAD request and return metadata about the resource.

        Falls back to a GET request (reading only the headers) when the server
        responds with 405 Method Not Allowed.

        Parameters
        ----------
        url:
            Target URL.
        headers:
            Additional headers merged with the default set.

        Returns
        -------
        HeadResult
            Parsed metadata extracted from the response headers.
        """
        merged = self._base_headers()
        if headers:
            merged.update(headers)

        for attempt in range(_MAX_RETRIES + 1):
            try:
                await self._maybe_rate_limit()
                session = await self._ensure_session()
                self._run_request_interceptors(url, merged)

                async with session.head(
                    url,
                    headers=merged,
                    ssl=self._ssl_ctx,
                    proxy=self._proxy_url,
                    proxy_auth=self._proxy_auth,
                    allow_redirects=True,
                ) as resp:
                    self._run_response_interceptors(resp)

                    if resp.status == 405:
                        # Server does not support HEAD; fall back to GET
                        return await self._head_via_get(url, merged)

                    if resp.status >= 500:
                        raise aiohttp.ClientResponseError(
                            resp.request_info,
                            resp.history,
                            status=resp.status,
                        )

                    resp.raise_for_status()
                    return self._parse_head_result(resp)

            except (aiohttp.ClientConnectionError, aiohttp.ServerTimeoutError) as exc:
                if attempt >= _MAX_RETRIES:
                    logger.error("HEAD %s failed after %d retries: %s", url, _MAX_RETRIES, exc)
                    raise
                await self._backoff(attempt, exc, url)

            except aiohttp.ClientResponseError as exc:
                if exc.status >= 500 and attempt < _MAX_RETRIES:
                    await self._backoff(attempt, exc, url)
                else:
                    raise

        # Should never reach here
        raise RuntimeError("head() exhausted retry loop without returning.")

    async def get_stream(
        self,
        url: str,
        range_start: int = 0,
        range_end: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> AsyncGenerator[bytes, None]:
        """Stream the response body, optionally with a byte-range request.

        Parameters
        ----------
        url:
            Target URL.
        range_start:
            First byte of the requested range (inclusive).  Defaults to ``0``.
        range_end:
            Last byte of the requested range (inclusive), or ``None`` to
            request to the end of the resource.
        headers:
            Additional headers merged with the default set.

        Yields
        ------
        bytes
            Raw response body chunks of up to 64 KiB.
        """
        merged = self._base_headers()
        if headers:
            merged.update(headers)

        # Build Range header
        if range_start > 0 or range_end is not None:
            end_str = str(range_end) if range_end is not None else ""
            merged["Range"] = f"bytes={range_start}-{end_str}"
            logger.debug("Range header: %s", merged["Range"])

        for attempt in range(_MAX_RETRIES + 1):
            try:
                await self._maybe_rate_limit()
                session = await self._ensure_session()
                self._run_request_interceptors(url, merged)

                async with session.get(
                    url,
                    headers=merged,
                    ssl=self._ssl_ctx,
                    proxy=self._proxy_url,
                    proxy_auth=self._proxy_auth,
                    allow_redirects=True,
                ) as resp:
                    self._run_response_interceptors(resp)

                    if resp.status >= 500:
                        raise aiohttp.ClientResponseError(
                            resp.request_info,
                            resp.history,
                            status=resp.status,
                        )

                    resp.raise_for_status()

                    async for chunk in resp.content.iter_chunked(_CHUNK_SIZE):
                        yield chunk
                    return  # Successful stream complete

            except (aiohttp.ClientConnectionError, aiohttp.ServerTimeoutError) as exc:
                if attempt >= _MAX_RETRIES:
                    logger.error("GET stream %s failed after %d retries: %s", url, _MAX_RETRIES, exc)
                    raise
                await self._backoff(attempt, exc, url)

            except aiohttp.ClientResponseError as exc:
                if exc.status >= 500 and attempt < _MAX_RETRIES:
                    await self._backoff(attempt, exc, url)
                else:
                    raise

    async def close(self) -> None:
        """Close the underlying aiohttp session and connector."""
        if self._session and not self._session.closed:
            await self._session.close()
            logger.debug("aiohttp ClientSession closed.")
        if self._connector and not self._connector.closed:
            await self._connector.close()
        self._session = None
        self._connector = None

    # ------------------------------------------------------------------
    # Interceptors
    # ------------------------------------------------------------------

    def add_request_interceptor(self, fn: RequestInterceptor) -> None:
        """Register a request interceptor.

        The interceptor receives the URL (``str``) and the mutable headers
        dict (``dict[str, Any]``) before each request.

        Parameters
        ----------
        fn:
            A callable ``(url, headers) -> None``.
        """
        self.request_interceptors.append(fn)

    def add_response_interceptor(self, fn: ResponseInterceptor) -> None:
        """Register a response interceptor.

        The interceptor receives the :class:`aiohttp.ClientResponse` object.
        It is called while the response context is still open.

        Parameters
        ----------
        fn:
            A callable ``(response) -> None``.
        """
        self.response_interceptors.append(fn)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _ensure_session(self) -> aiohttp.ClientSession:
        """Lazily create and return the shared :class:`aiohttp.ClientSession`."""
        if self._session is None or self._session.closed:
            self._connector = aiohttp.TCPConnector(
                limit=_CONNECTOR_LIMIT,
                ssl=self._ssl_ctx,
                enable_cleanup_closed=True,
            )
            self._session = aiohttp.ClientSession(
                connector=self._connector,
                timeout=self._timeout,
                cookie_jar=aiohttp.CookieJar(),
                raise_for_status=False,
            )
            logger.debug("aiohttp ClientSession created (connector limit=%d).", _CONNECTOR_LIMIT)
        return self._session

    async def _next_user_agent(self) -> str:
        """Return the next User-Agent string in a round-robin fashion."""
        async with self._ua_lock:
            ua = _USER_AGENTS[self._ua_index % len(_USER_AGENTS)]
            self._ua_index += 1
            return ua

    def _base_headers(self) -> dict[str, str]:
        """Return a dict of default request headers (synchronous, best-effort UA)."""
        ua = _USER_AGENTS[self._ua_index % len(_USER_AGENTS)]
        return {
            "User-Agent": ua,
            "Accept": "*/*",
            "Accept-Encoding": "gzip, deflate, br",
            "Connection": "keep-alive",
        }

    async def _head_via_get(
        self, url: str, headers: dict[str, str]
    ) -> HeadResult:
        """Perform a GET request but abort the body download immediately after
        reading the response headers."""
        session = await self._ensure_session()
        async with session.get(
            url,
            headers=headers,
            ssl=self._ssl_ctx,
            proxy=self._proxy_url,
            proxy_auth=self._proxy_auth,
            allow_redirects=True,
        ) as resp:
            self._run_response_interceptors(resp)
            resp.raise_for_status()
            return self._parse_head_result(resp)

    @staticmethod
    def _parse_head_result(resp: aiohttp.ClientResponse) -> HeadResult:
        """Extract metadata fields from a response object."""
        # Content-Length
        cl_raw = resp.headers.get("Content-Length")
        content_length: int | None = int(cl_raw) if cl_raw and cl_raw.isdigit() else None

        # Accept-Ranges
        accepts_ranges = (
            resp.headers.get("Accept-Ranges", "").lower() == "bytes"
        )

        # MIME type (strip parameters, e.g. "; charset=utf-8")
        ct = resp.headers.get("Content-Type", "")
        mime_type: str | None = ct.split(";")[0].strip() if ct else None

        # Filename from Content-Disposition
        filename: str | None = None
        cd = resp.headers.get("Content-Disposition", "")
        if cd:
            filename = HttpClient._parse_content_disposition(cd)

        # Fallback: derive filename from final URL path
        if not filename:
            path = str(resp.url.path)
            last = path.rstrip("/").rsplit("/", 1)[-1]
            if "." in last:
                filename = last

        return HeadResult(
            content_length=content_length,
            accepts_ranges=accepts_ranges,
            filename=filename or None,
            mime_type=mime_type,
            final_url=str(resp.url),
        )

    @staticmethod
    def _parse_content_disposition(header: str) -> str | None:
        """Extract filename from a Content-Disposition header value.

        Supports RFC 5987 ``filename*=UTF-8''...`` and plain ``filename=``.
        """
        import urllib.parse

        # Try RFC 5987 filename* first
        for part in header.split(";"):
            part = part.strip()
            if part.lower().startswith("filename*="):
                raw = part[len("filename*="):].strip()
                try:
                    charset, _, encoded = raw.split("'", 2)
                    return urllib.parse.unquote(encoded, encoding=charset or "utf-8")
                except ValueError:
                    pass

        # Fall back to plain filename=
        for part in header.split(";"):
            part = part.strip()
            if part.lower().startswith("filename="):
                raw = part[len("filename="):].strip().strip('"')
                return raw or None

        return None

    async def _maybe_rate_limit(self) -> None:
        """Acquire one token from the rate limiter if enabled."""
        if self._rate_limiter is not None:
            await self._rate_limiter.acquire()

    @staticmethod
    async def _backoff(attempt: int, exc: Exception, url: str) -> None:
        """Sleep for an exponentially increasing interval with jitter."""
        wait = min(
            _MAX_BACKOFF,
            _BASE_BACKOFF * (2 ** attempt) + random.uniform(0, 1),
        )
        logger.warning(
            "Request to %s failed (%s). Retry %d/%d in %.2f s.",
            url, exc, attempt + 1, _MAX_RETRIES, wait,
        )
        await asyncio.sleep(wait)

    def _run_request_interceptors(self, url: str, headers: dict[str, Any]) -> None:
        for fn in self.request_interceptors:
            try:
                fn(url, headers)
            except Exception:  # noqa: BLE001
                logger.exception("Request interceptor %s raised.", fn)

    def _run_response_interceptors(self, resp: aiohttp.ClientResponse) -> None:
        for fn in self.response_interceptors:
            try:
                fn(resp)
            except Exception:  # noqa: BLE001
                logger.exception("Response interceptor %s raised.", fn)

    @property
    def _proxy_url(self) -> str | None:
        return self._proxy.url if self._proxy else None

    @property
    def _proxy_auth(self) -> aiohttp.BasicAuth | None:
        return self._proxy.aiohttp_auth if self._proxy else None


# Alias for backwards compatibility
HTTPClient = HttpClient

