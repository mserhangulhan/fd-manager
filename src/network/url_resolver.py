"""
src/network/url_resolver.py
===========================
URL Resolver for the Free Download Manager.

Inspects, normalises, and resolves arbitrary URLs, data: URIs, and magnet:
links before downloading begins.

Responsibilities
----------------
* Perform HEAD requests (with transparent GET fallback) to determine file size,
  resumability (Accept-Ranges), MIME type, and server-suggested filename.
* Handle RFC 2397 ``data:`` URIs (decodes base64 or percent-encoded payload).
* Handle ``magnet:`` links (extracts the ``dn`` display name parameter).
* Parse RFC 5987 / RFC 6266 ``Content-Disposition`` headers correctly,
  including ``filename*=UTF-8''...`` encodings.
* Map MIME types to file extensions via an embedded dictionary + Python's
  ``mimetypes`` module.
* Sanitize filenames for the Windows filesystem (strips illegal characters,
  trailing dots/spaces, and Windows reserved names like CON, PRN, AUX, etc.).
* Provide a ``get_unique_filename(path)`` helper that appends ``(1)``,
  ``(2)`` … when a collision exists on disk.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import os
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.network.http_client import HttpClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Characters forbidden in Windows filenames.
_WINDOWS_FORBIDDEN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: Reserved base filenames in Windows (case-insensitive).
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }
)

#: Common MIME type → preferred extension mapping (overrides/augments mimetypes).
_MIME_TO_EXT: dict[str, str] = {
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/x-rar-compressed": ".rar",
    "application/vnd.rar": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/x-tar": ".tar",
    "application/gzip": ".tar.gz",
    "application/x-gzip": ".tar.gz",
    "application/x-bzip2": ".tar.bz2",
    "application/x-xz": ".tar.xz",
    "application/pdf": ".pdf",
    "application/vnd.android.package-archive": ".apk",
    "application/x-msdos-program": ".exe",
    "application/x-msdownload": ".exe",
    "application/octet-stream": "",
    "application/epub+zip": ".epub",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/json": ".json",
    "video/mp4": ".mp4",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "video/quicktime": ".mov",
    "video/x-flv": ".flv",
    "video/webm": ".webm",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "text/plain": ".txt",
    "text/html": ".html",
}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ResolvedURL:
    """Metadata describing a resolved download resource.

    Attributes
    ----------
    url:
        The initial URL requested.
    final_url:
        The URL after all HTTP redirects have been followed.
    filename:
        Sanitized, ready-to-use filename for saving the download.
    size:
        Total size in bytes, or ``None`` when the server did not report it.
    mime_type:
        MIME type (without parameters), or ``None``.
    accepts_ranges:
        ``True`` if the server supports HTTP byte-range requests (resumable).
    content_disposition:
        The raw ``Content-Disposition`` header value, if one was returned.
    is_resumable:
        Alias property for ``accepts_ranges``.
    data_payload:
        Raw bytes payload when the URL was a ``data:`` URI; otherwise ``None``.
    """

    url: str
    final_url: str
    filename: str
    size: int | None
    mime_type: str | None
    accepts_ranges: bool
    content_disposition: str | None = None
    data_payload: bytes | None = None

    @property
    def is_resumable(self) -> bool:
        """``True`` if byte-range downloads can be used."""
        return self.accepts_ranges and (self.size is not None and self.size > 0)


# ---------------------------------------------------------------------------
# Helper functions (also exposed at module level)
# ---------------------------------------------------------------------------

def sanitize_filename(name: str, fallback: str = "download") -> str:
    """Sanitize a filename so that it is safe to write on Windows.

    * Removes forbidden characters: ``< > : " / \\ | ? *`` and control characters.
    * Strips leading and trailing dots and whitespace.
    * Replaces Windows reserved device names (``CON``, ``PRN``, ``AUX``, ``NUL``,
      ``COM1``–``COM9``, ``LPT1``–``LPT9``).
    * Limits the length of the filename to 255 characters (preserving extension).

    Parameters
    ----------
    name:
        Raw, untrusted filename string.
    fallback:
        Name to use if *name* becomes empty after sanitisation.

    Returns
    -------
    str
        Safe filename.
    """
    if not name:
        return fallback

    # Unquote URL encoding if present
    name = urllib.parse.unquote(name)

    # Strip forbidden characters
    name = _WINDOWS_FORBIDDEN_CHARS.sub("_", name)

    # Strip leading/trailing dots and spaces (Windows ignores them, can cause issues)
    name = name.strip(". ")

    # Check for empty string
    if not name:
        name = fallback

    # Check against reserved names
    stem, ext = os.path.splitext(name)
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"
        name = stem + ext

    # Truncate to 255 chars preserving extension
    max_len = 255
    if len(name) > max_len:
        if ext:
            stem_limit = max_len - len(ext)
            stem = stem[:stem_limit]
            name = stem + ext
        else:
            name = name[:max_len]

    return name or fallback


def get_unique_filename(path: Path) -> Path:
    """Return a non-colliding path by appending ``(1)``, ``(2)`` … if *path* exists.

    Parameters
    ----------
    path:
        Target file path.

    Returns
    -------
    Path
        An unused file path in the same directory.
    """
    if not path.exists():
        return path

    stem = path.stem
    suffix = path.suffix
    directory = path.parent
    counter = 1

    while True:
        candidate = directory / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def parse_content_disposition(header: str) -> str | None:
    """Parse a ``Content-Disposition`` header value per RFC 5987 / RFC 6266.

    Prefers ``filename*=UTF-8''<encoded>`` over plain ``filename="..."``.

    Parameters
    ----------
    header:
        Raw header value, e.g. ``attachment; filename*=UTF-8''foo%20bar.zip``.

    Returns
    -------
    str | None
        Extracted filename, or ``None`` if not found.
    """
    # Look for RFC 5987 encoded filename: filename*=charset'lang'value
    star_match = re.search(
        r"""filename\*\s*=\s*([^'"]+)'([^']*)'([^;\s]+)""",
        header,
        re.IGNORECASE,
    )
    if star_match:
        charset = star_match.group(1).strip()
        encoded = star_match.group(3).strip()
        try:
            return urllib.parse.unquote(encoded, encoding=charset or "utf-8")
        except (LookupError, UnicodeDecodeError):
            pass

    # Look for standard filename="value" or filename=value
    plain_match = re.search(
        r"""filename\s*=\s*(?:"([^"]+)"|([^\s;]+))""",
        header,
        re.IGNORECASE,
    )
    if plain_match:
        return plain_match.group(1) or plain_match.group(2)

    return None


def mime_to_extension(mime_type: str) -> str:
    """Return the preferred file extension (with leading dot) for a MIME type.

    Parameters
    ----------
    mime_type:
        e.g. ``"application/zip"``

    Returns
    -------
    str
        e.g. ``".zip"``, or ``""`` if unknown.
    """
    normalized = mime_type.lower().strip()
    if normalized in _MIME_TO_EXT:
        return _MIME_TO_EXT[normalized]
    ext = mimetypes.guess_extension(normalized)
    return ext or ""


# ---------------------------------------------------------------------------
# URL Resolver class
# ---------------------------------------------------------------------------

class URLResolver:
    """Resolves arbitrary URLs to their metadata before downloading starts.

    Parameters
    ----------
    http_client:
        Optional :class:`HttpClient` instance.  A default client is created
        lazily if none is provided.
    """

    def __init__(self, http_client: HttpClient | None = None) -> None:
        self._http_client = http_client
        self._owns_client = http_client is None

    async def resolve(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> ResolvedURL:
        """Resolve *url* and return a :class:`ResolvedURL` with file metadata.

        Supports:
        * ``http://`` and ``https://`` URLs (HEAD + GET fallback).
        * ``data:`` URIs (decodes base64 or percent-encoded data).
        * ``magnet:`` links (extracts the ``dn`` display name).

        Parameters
        ----------
        url:
            Target URL string.
        headers:
            Optional HTTP request headers to include in the probe.

        Returns
        -------
        ResolvedURL
            Metadata including final URL, filename, size, MIME type, etc.

        Raises
        ------
        ValueError
            When the URL scheme is unsupported or malformed.
        aiohttp.ClientError
            When an HTTP error occurs.
        """
        url = url.strip()

        if url.startswith("data:"):
            return self._resolve_data_uri(url)

        if url.startswith("magnet:"):
            return self._resolve_magnet(url)

        parsed = urllib.parse.urlparse(url)
        if parsed.scheme in ("http", "https"):
            return await self._resolve_http(url, headers)

        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r} in URL {url!r}")

    async def close(self) -> None:
        """Close the internal HTTP client if this resolver created it."""
        if self._owns_client and self._http_client is not None:
            await self._http_client.close()
            self._http_client = None

    # ------------------------------------------------------------------
    # Private resolver implementations
    # ------------------------------------------------------------------

    async def _resolve_http(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> ResolvedURL:
        """Probe an HTTP/HTTPS URL via HEAD (with GET fallback)."""
        client = await self._get_client()
        head_result = await client.head(url, headers=headers)

        final_url = head_result.final_url
        size = head_result.content_length
        accepts_ranges = head_result.accepts_ranges
        mime_type = head_result.mime_type

        # Determine filename
        filename = self._determine_filename(
            suggested=head_result.filename,
            url=final_url,
            mime_type=mime_type,
        )

        logger.debug(
            "Resolved HTTP URL: %s -> %s (size=%s, mime=%s, ranges=%s)",
            url, filename, size, mime_type, accepts_ranges,
        )

        return ResolvedURL(
            url=url,
            final_url=final_url,
            filename=filename,
            size=size,
            mime_type=mime_type,
            accepts_ranges=accepts_ranges,
            content_disposition=None,
        )

    def _resolve_data_uri(self, uri: str) -> ResolvedURL:
        """Parse an RFC 2397 data: URI.

        Format: ``data:[<mediatype>][;base64],<data>``
        """
        # Strip the "data:" prefix
        payload_part = uri[len("data:"):]

        if "," not in payload_part:
            raise ValueError("Malformed data URI: missing comma separator.")

        metadata_part, encoded_data = payload_part.split(",", 1)

        is_base64 = False
        mime_type = "text/plain"

        parts = [p.strip() for p in metadata_part.split(";") if p.strip()]
        for part in parts:
            if part.lower() == "base64":
                is_base64 = True
            elif "/" in part:
                mime_type = part.lower()

        if is_base64:
            try:
                data_bytes = base64.b64decode(encoded_data)
            except Exception as exc:
                raise ValueError(f"Failed to decode base64 data URI: {exc}") from exc
        else:
            data_bytes = urllib.parse.unquote_to_bytes(encoded_data)

        ext = mime_to_extension(mime_type) or ".bin"
        filename = sanitize_filename(f"download{ext}")

        logger.debug("Resolved data URI: mime=%s, size=%d bytes", mime_type, len(data_bytes))

        return ResolvedURL(
            url=uri,
            final_url=uri,
            filename=filename,
            size=len(data_bytes),
            mime_type=mime_type,
            accepts_ranges=False,
            data_payload=data_bytes,
        )

    def _resolve_magnet(self, uri: str) -> ResolvedURL:
        """Extract metadata from a magnet: URI.

        Supports the ``dn`` (display name) parameter.
        """
        # Parse query string of magnet link
        query = uri[len("magnet:?"):] if uri.startswith("magnet:?") else ""
        params = urllib.parse.parse_qs(query)

        # "dn" is the display name
        display_name = params.get("dn", [None])[0]
        if display_name:
            filename = sanitize_filename(display_name)
        else:
            # Fall back to info hash (xt parameter)
            xt = params.get("xt", [""])[0]
            hash_part = xt.split(":")[-1] if xt else "torrent"
            filename = sanitize_filename(f"magnet_{hash_part}.torrent")

        logger.debug("Resolved magnet URI: filename=%s", filename)

        return ResolvedURL(
            url=uri,
            final_url=uri,
            filename=filename,
            size=None,
            mime_type="application/x-bittorrent",
            accepts_ranges=False,
        )

    # ------------------------------------------------------------------
    # Filename determination logic
    # ------------------------------------------------------------------

    def _determine_filename(
        self,
        suggested: str | None,
        url: str,
        mime_type: str | None,
    ) -> str:
        """Select the best filename from the suggested name, the URL path, or
        the MIME type.

        Parameters
        ----------
        suggested:
            Filename extracted from ``Content-Disposition`` or similar.
        url:
            Final URL after redirects.
        mime_type:
            MIME type string.

        Returns
        -------
        str
            A sanitized, non-empty filename.
        """
        # 1. Use suggested filename if provided and has an extension
        if suggested:
            candidate = sanitize_filename(suggested)
            _, ext = os.path.splitext(candidate)
            if ext:
                return candidate

        # 2. Extract from URL path
        parsed = urllib.parse.urlparse(url)
        path = urllib.parse.unquote(parsed.path).rstrip("/")
        last_segment = path.rsplit("/", 1)[-1] if "/" in path else path

        if last_segment:
            candidate = sanitize_filename(last_segment)
            stem, ext = os.path.splitext(candidate)
            if ext:
                return candidate

        # 3. Base filename from suggested or last_segment, append MIME extension
        base_name = suggested or last_segment or "download"
        base_name = sanitize_filename(base_name)
        stem, _ = os.path.splitext(base_name)

        if mime_type:
            ext = mime_to_extension(mime_type)
            if ext:
                return f"{stem}{ext}"

        # 4. Final fallback
        return base_name if "." in base_name else f"{base_name}.bin"

    async def _get_client(self) -> HttpClient:
        """Lazily initialize and return the HTTP client."""
        if self._http_client is None:
            self._http_client = HttpClient()
        return self._http_client
