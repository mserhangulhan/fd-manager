"""
Supported Sites Registry.
Lists 50+ popular video sites with metadata and configuration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import Optional
from urllib.parse import urlparse


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class SiteCategory(Enum):
    VIDEO_SHARING = auto()
    SOCIAL_MEDIA  = auto()
    EDUCATION     = auto()
    NEWS          = auto()
    MUSIC         = auto()
    SPORTS        = auto()
    STREAMING     = auto()
    ADULT         = auto()


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SiteInfo:
    """Metadata and configuration for a single supported site."""

    name: str
    url: str                            # canonical homepage URL
    category: SiteCategory
    requires_login: bool = False
    rate_limit_rpm: Optional[int] = None   # requests per minute; None = unknown
    notes: str = ""
    icon_color: str = "#666666"         # hex colour for UI display


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

SUPPORTED_SITES: dict[str, SiteInfo] = {

    # ---- Video sharing ---------------------------------------------------
    "youtube": SiteInfo(
        name="YouTube",
        url="https://www.youtube.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Largest video platform. Supports playlists, channels, Shorts.",
        icon_color="#FF0000",
    ),
    "vimeo": SiteInfo(
        name="Vimeo",
        url="https://vimeo.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="High-quality independent video hosting.",
        icon_color="#1AB7EA",
    ),
    "dailymotion": SiteInfo(
        name="Dailymotion",
        url="https://www.dailymotion.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="French video platform.",
        icon_color="#0066DC",
    ),
    "rumble": SiteInfo(
        name="Rumble",
        url="https://rumble.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Alternative video platform.",
        icon_color="#85C742",
    ),
    "bitchute": SiteInfo(
        name="BitChute",
        url="https://www.bitchute.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="P2P-based video platform.",
        icon_color="#F87818",
    ),
    "peertube": SiteInfo(
        name="PeerTube",
        url="https://joinpeertube.org",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Federated, open-source video platform.",
        icon_color="#F1680D",
    ),
    "odysee": SiteInfo(
        name="Odysee",
        url="https://odysee.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Blockchain-based video sharing.",
        icon_color="#E50054",
    ),

    # ---- Social media ----------------------------------------------------
    "facebook": SiteInfo(
        name="Facebook",
        url="https://www.facebook.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=True,
        rate_limit_rpm=30,
        notes="Login may be required for private content.",
        icon_color="#1877F2",
    ),
    "instagram": SiteInfo(
        name="Instagram",
        url="https://www.instagram.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=True,
        rate_limit_rpm=20,
        notes="Reels, posts, and stories. Login usually required.",
        icon_color="#E1306C",
    ),
    "twitter": SiteInfo(
        name="Twitter / X",
        url="https://x.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Formerly Twitter. Guest access limited.",
        icon_color="#000000",
    ),
    "tiktok": SiteInfo(
        name="TikTok",
        url="https://www.tiktok.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Short-form video. Region restrictions may apply.",
        icon_color="#010101",
    ),
    "reddit": SiteInfo(
        name="Reddit",
        url="https://www.reddit.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Native Reddit videos and embedded content.",
        icon_color="#FF4500",
    ),
    "linkedin": SiteInfo(
        name="LinkedIn",
        url="https://www.linkedin.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=True,
        rate_limit_rpm=20,
        notes="Professional network video posts.",
        icon_color="#0A66C2",
    ),
    "snapchat": SiteInfo(
        name="Snapchat",
        url="https://www.snapchat.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Spotlight and public stories.",
        icon_color="#FFFC00",
    ),
    "pinterest": SiteInfo(
        name="Pinterest",
        url="https://www.pinterest.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Video pins.",
        icon_color="#E60023",
    ),

    # ---- Streaming -------------------------------------------------------
    "twitch": SiteInfo(
        name="Twitch",
        url="https://www.twitch.tv",
        category=SiteCategory.STREAMING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="VODs and clips. Live streams need special handling.",
        icon_color="#9146FF",
    ),
    "crunchyroll": SiteInfo(
        name="Crunchyroll",
        url="https://www.crunchyroll.com",
        category=SiteCategory.STREAMING,
        requires_login=True,
        rate_limit_rpm=30,
        notes="Anime streaming. Premium login required for HD.",
        icon_color="#F47521",
    ),
    "funimation": SiteInfo(
        name="Funimation",
        url="https://www.funimation.com",
        category=SiteCategory.STREAMING,
        requires_login=True,
        rate_limit_rpm=30,
        notes="Anime streaming service.",
        icon_color="#5B0BB5",
    ),
    "plutotv": SiteInfo(
        name="Pluto TV",
        url="https://pluto.tv",
        category=SiteCategory.STREAMING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Free ad-supported streaming.",
        icon_color="#FFC72C",
    ),
    "tubi": SiteInfo(
        name="Tubi",
        url="https://tubitv.com",
        category=SiteCategory.STREAMING,
        requires_login=False,
        rate_limit_rpm=None,
        notes="Free streaming service.",
        icon_color="#FA4D31",
    ),
    "peacock": SiteInfo(
        name="Peacock",
        url="https://www.peacocktv.com",
        category=SiteCategory.STREAMING,
        requires_login=True,
        rate_limit_rpm=None,
        notes="NBC streaming service. Some content free.",
        icon_color="#0033CC",
    ),
    "paramountplus": SiteInfo(
        name="Paramount+",
        url="https://www.paramountplus.com",
        category=SiteCategory.STREAMING,
        requires_login=True,
        rate_limit_rpm=None,
        notes="CBS / Paramount streaming service.",
        icon_color="#0064FF",
    ),

    # ---- Music -----------------------------------------------------------
    "spotify": SiteInfo(
        name="Spotify",
        url="https://open.spotify.com",
        category=SiteCategory.MUSIC,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Podcast episodes only (music is DRM-protected).",
        icon_color="#1DB954",
    ),
    "soundcloud": SiteInfo(
        name="SoundCloud",
        url="https://soundcloud.com",
        category=SiteCategory.MUSIC,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Public tracks and playlists.",
        icon_color="#FF5500",
    ),
    "bandcamp": SiteInfo(
        name="Bandcamp",
        url="https://bandcamp.com",
        category=SiteCategory.MUSIC,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Independent music. Free tracks and albums.",
        icon_color="#1DA0C3",
    ),
    "mixcloud": SiteInfo(
        name="Mixcloud",
        url="https://www.mixcloud.com",
        category=SiteCategory.MUSIC,
        requires_login=False,
        rate_limit_rpm=30,
        notes="DJ mixes and radio shows.",
        icon_color="#314359",
    ),

    # ---- Education -------------------------------------------------------
    "udemy": SiteInfo(
        name="Udemy",
        url="https://www.udemy.com",
        category=SiteCategory.EDUCATION,
        requires_login=True,
        rate_limit_rpm=20,
        notes="Paid courses. Login required. DRM on some content.",
        icon_color="#A435F0",
    ),
    "coursera": SiteInfo(
        name="Coursera",
        url="https://www.coursera.org",
        category=SiteCategory.EDUCATION,
        requires_login=True,
        rate_limit_rpm=20,
        notes="University courses. Enrollment required.",
        icon_color="#0056D2",
    ),
    "khanacademy": SiteInfo(
        name="Khan Academy",
        url="https://www.khanacademy.org",
        category=SiteCategory.EDUCATION,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Free educational videos.",
        icon_color="#14BF96",
    ),
    "linkedinlearning": SiteInfo(
        name="LinkedIn Learning",
        url="https://www.linkedin.com/learning",
        category=SiteCategory.EDUCATION,
        requires_login=True,
        rate_limit_rpm=20,
        notes="Formerly Lynda.com. Subscription required.",
        icon_color="#0A66C2",
    ),
    "ted": SiteInfo(
        name="TED",
        url="https://www.ted.com",
        category=SiteCategory.EDUCATION,
        requires_login=False,
        rate_limit_rpm=60,
        notes="TED Talks and TEDx events.",
        icon_color="#E62B1E",
    ),
    "skillshare": SiteInfo(
        name="Skillshare",
        url="https://www.skillshare.com",
        category=SiteCategory.EDUCATION,
        requires_login=True,
        rate_limit_rpm=20,
        notes="Creative courses. Subscription required.",
        icon_color="#00DE76",
    ),

    # ---- News ------------------------------------------------------------
    "cnn": SiteInfo(
        name="CNN",
        url="https://edition.cnn.com",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="News video clips.",
        icon_color="#CC0000",
    ),
    "bbc": SiteInfo(
        name="BBC",
        url="https://www.bbc.co.uk",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Region-restricted outside UK for iPlayer.",
        icon_color="#BB1919",
    ),
    "nbc": SiteInfo(
        name="NBC",
        url="https://www.nbc.com",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="NBC News clips and show excerpts.",
        icon_color="#0040FF",
    ),
    "cbs": SiteInfo(
        name="CBS",
        url="https://www.cbs.com",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="CBS News and show clips.",
        icon_color="#003366",
    ),
    "fox": SiteInfo(
        name="Fox",
        url="https://www.fox.com",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Fox News and entertainment clips.",
        icon_color="#003366",
    ),
    "abcnews": SiteInfo(
        name="ABC News",
        url="https://abcnews.go.com",
        category=SiteCategory.NEWS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="ABC News video clips.",
        icon_color="#003087",
    ),

    # ---- Sports ----------------------------------------------------------
    "espn": SiteInfo(
        name="ESPN",
        url="https://www.espn.com",
        category=SiteCategory.SPORTS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Sports highlights and replays.",
        icon_color="#D40000",
    ),
    "nfl": SiteInfo(
        name="NFL",
        url="https://www.nfl.com",
        category=SiteCategory.SPORTS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="NFL game highlights and replays.",
        icon_color="#013369",
    ),
    "nba": SiteInfo(
        name="NBA",
        url="https://www.nba.com",
        category=SiteCategory.SPORTS,
        requires_login=False,
        rate_limit_rpm=60,
        notes="NBA highlights and game recaps.",
        icon_color="#1D428A",
    ),

    # ---- Asian / regional platforms --------------------------------------
    "bilibili": SiteInfo(
        name="Bilibili",
        url="https://www.bilibili.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Chinese video platform. Some content requires login.",
        icon_color="#00A1D6",
    ),
    "rutube": SiteInfo(
        name="Rutube",
        url="https://rutube.ru",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Russian video platform.",
        icon_color="#112B4B",
    ),
    "vk": SiteInfo(
        name="VK",
        url="https://vk.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=True,
        rate_limit_rpm=30,
        notes="Russian social network. Login often required.",
        icon_color="#4680C2",
    ),
    "odnoklassniki": SiteInfo(
        name="Odnoklassniki (OK.ru)",
        url="https://ok.ru",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Russian social network video.",
        icon_color="#EE8208",
    ),
    "niconico": SiteInfo(
        name="Niconico",
        url="https://www.nicovideo.jp",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=True,
        rate_limit_rpm=30,
        notes="Japanese video platform. Login required for HD.",
        icon_color="#252525",
    ),
    "youku": SiteInfo(
        name="Youku",
        url="https://www.youku.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Chinese video platform.",
        icon_color="#1A98F7",
    ),
    "iqiyi": SiteInfo(
        name="iQiyi",
        url="https://www.iqiyi.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Chinese streaming service.",
        icon_color="#00BE06",
    ),
    "weibo": SiteInfo(
        name="Weibo",
        url="https://weibo.com",
        category=SiteCategory.SOCIAL_MEDIA,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Chinese microblogging video.",
        icon_color="#E6162D",
    ),

    # ---- Short / GIF / clip platforms ------------------------------------
    "coub": SiteInfo(
        name="Coub",
        url="https://coub.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Looped video clips.",
        icon_color="#2F9A00",
    ),
    "gfycat": SiteInfo(
        name="Gfycat",
        url="https://gfycat.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="GIF/webm clips.",
        icon_color="#54A9EB",
    ),
    "imgur": SiteInfo(
        name="Imgur",
        url="https://imgur.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Image and video hosting.",
        icon_color="#1BB76E",
    ),
    "streamable": SiteInfo(
        name="Streamable",
        url="https://streamable.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=60,
        notes="Short video clip sharing.",
        icon_color="#323232",
    ),

    # ---- Enterprise / embedded players ----------------------------------
    "vidyard": SiteInfo(
        name="Vidyard",
        url="https://www.vidyard.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Business video platform.",
        icon_color="#54C3A5",
    ),
    "wistia": SiteInfo(
        name="Wistia",
        url="https://wistia.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Marketing video hosting.",
        icon_color="#54FA9B",
    ),
    "brightcove": SiteInfo(
        name="Brightcove",
        url="https://www.brightcove.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Enterprise video platform embedded on many sites.",
        icon_color="#EC6225",
    ),
    "jwplayer": SiteInfo(
        name="JW Player",
        url="https://www.jwplayer.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Embedded player used across thousands of sites.",
        icon_color="#FF7A00",
    ),
    "kaltura": SiteInfo(
        name="Kaltura",
        url="https://kaltura.com",
        category=SiteCategory.VIDEO_SHARING,
        requires_login=False,
        rate_limit_rpm=30,
        notes="Open-source video platform for education and enterprise.",
        icon_color="#009EDF",
    ),
}


# ---------------------------------------------------------------------------
# Domain → key mapping (derived automatically)
# ---------------------------------------------------------------------------

def _build_domain_map() -> dict[str, str]:
    """Build a mapping from domain fragments to registry keys."""
    mapping: dict[str, str] = {}
    for key, info in SUPPORTED_SITES.items():
        try:
            host = urlparse(info.url).netloc.lower().lstrip("www.")
            mapping[host] = key
        except Exception:
            pass
    # Add extra aliases
    extras: dict[str, str] = {
        "youtu.be": "youtube",
        "y2u.be": "youtube",
        "m.youtube.com": "youtube",
        "music.youtube.com": "youtube",
        "twitter.com": "twitter",
        "x.com": "twitter",
        "t.co": "twitter",
        "fb.com": "facebook",
        "fb.watch": "facebook",
        "vm.tiktok.com": "tiktok",
        "m.twitch.tv": "twitch",
        "clips.twitch.tv": "twitch",
        "open.spotify.com": "spotify",
        "on.soundcloud.com": "soundcloud",
        "lnkd.in": "linkedin",
        "ok.ru": "odnoklassniki",
        "tv.bilibili.com": "bilibili",
    }
    mapping.update(extras)
    return mapping


_DOMAIN_MAP: dict[str, str] = _build_domain_map()


# ---------------------------------------------------------------------------
# Public helper functions
# ---------------------------------------------------------------------------

def is_supported(url: str) -> bool:
    """
    Return *True* when *url* belongs to a site in the registry.

    Parameters
    ----------
    url:
        Any URL string (must include scheme).
    """
    return get_site_info(url) is not None


def get_site_info(url: str) -> Optional[SiteInfo]:
    """
    Look up the :py:class:`SiteInfo` entry for *url*.

    Returns *None* when the site is not in the registry (yt-dlp may still
    support it — the registry is for display / rate-limiting purposes).

    Parameters
    ----------
    url:
        Any URL string.
    """
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return None

    # Strip port
    host = host.split(":")[0]

    # Try exact match, then strip www.
    for candidate in [host, host.lstrip("www.")]:
        if candidate in _DOMAIN_MAP:
            key = _DOMAIN_MAP[candidate]
            return SUPPORTED_SITES.get(key)

    # Substring match as last resort
    for domain, key in _DOMAIN_MAP.items():
        if domain in host:
            return SUPPORTED_SITES.get(key)

    return None


def get_sites_by_category(category: SiteCategory) -> list[SiteInfo]:
    """
    Return all registry entries that belong to *category*.

    Parameters
    ----------
    category:
        A :py:class:`SiteCategory` enum member.

    Returns
    -------
    list[SiteInfo]
        Sorted alphabetically by name.
    """
    return sorted(
        (s for s in SUPPORTED_SITES.values() if s.category == category),
        key=lambda s: s.name.lower(),
    )
