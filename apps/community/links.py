"""
Links to videos and posts on other platforms. Only the link is stored; nothing
here calls any outside service. The page shows each platform's own player and
always an "Open in ..." button.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlparse

from apps.community.models import LinkKind
from apps.members.services import InvalidDetails

MAX_LENGTH = 300
_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_CODE = re.compile(r"[A-Za-z0-9_-]{5,40}")
_DIGITS = re.compile(r"\d{6,25}")

OPEN_LABELS = {
    LinkKind.YOUTUBE: "YouTube",
    LinkKind.INSTAGRAM: "Instagram",
    LinkKind.FACEBOOK: "Facebook",
    LinkKind.THREADS: "Threads",
    LinkKind.TIKTOK: "TikTok",
}


@dataclass(frozen=True)
class Link:
    kind: str
    url: str  # the clean web address that is stored and opened
    ident: str = ""  # YouTube video id, TikTok video id, or empty

    @property
    def label(self) -> str:
        return OPEN_LABELS[self.kind]

    @property
    def embed_src(self) -> str:
        """The address of the platform's own player, for kinds shown in an iframe."""
        if self.kind == LinkKind.YOUTUBE:
            return (
                f"https://www.youtube-nocookie.com/embed/{self.ident}"
                "?enablejsapi=1&playsinline=1&rel=0"
            )
        if self.kind == LinkKind.FACEBOOK:
            return "https://www.facebook.com/plugins/video.php?show_text=false&href=" + quote(
                self.url, safe=""
            )
        return ""


def _host(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def parse_link(text: str) -> Link:
    """The recognised link, or InvalidDetails("link_url", why)."""
    raw = (text or "").strip()
    if not raw or len(raw) > MAX_LENGTH:
        raise InvalidDetails("link_url", "invalid")
    parts = urlparse(raw)
    if parts.scheme != "https" or parts.username or parts.password or not parts.hostname:
        raise InvalidDetails("link_url", "invalid")
    host = _host(parts.hostname)
    path = parts.path.rstrip("/")
    query = parse_qs(parts.query)
    segments = [s for s in path.split("/") if s]

    if host in ("youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        video = ""
        if path == "/watch":
            video = (query.get("v") or [""])[0]
        elif len(segments) == 2 and segments[0] in ("shorts", "embed", "live"):
            video = segments[1]
        if _ID.fullmatch(video):
            return Link(LinkKind.YOUTUBE, f"https://www.youtube.com/watch?v={video}", video)
    elif host == "youtu.be" and len(segments) == 1 and _ID.fullmatch(segments[0]):
        return Link(LinkKind.YOUTUBE, f"https://www.youtube.com/watch?v={segments[0]}", segments[0])
    elif host == "instagram.com":
        if (
            len(segments) == 2
            and segments[0] in ("p", "reel", "tv")
            and _CODE.fullmatch(segments[1])
        ):
            return Link(
                LinkKind.INSTAGRAM, f"https://www.instagram.com/{segments[0]}/{segments[1]}/"
            )
        if len(segments) == 3 and segments[1] in ("p", "reel") and _CODE.fullmatch(segments[2]):
            return Link(
                LinkKind.INSTAGRAM, f"https://www.instagram.com/{segments[1]}/{segments[2]}/"
            )
    elif host in ("threads.net", "threads.com"):
        if len(segments) == 3 and segments[0].startswith("@") and segments[1] == "post":
            if _CODE.fullmatch(segments[2]):
                return Link(
                    LinkKind.THREADS, f"https://www.threads.net/{segments[0]}/post/{segments[2]}"
                )
    elif host == "tiktok.com":
        if len(segments) == 3 and segments[0].startswith("@") and segments[1] == "video":
            if _DIGITS.fullmatch(segments[2]):
                return Link(
                    LinkKind.TIKTOK,
                    f"https://www.tiktok.com/{segments[0]}/video/{segments[2]}",
                    segments[2],
                )
    elif host in ("facebook.com", "m.facebook.com", "fb.watch"):
        marks = ("videos", "posts", "reel", "watch", "share", "photo")
        if host == "fb.watch" and len(segments) == 1:
            return Link(LinkKind.FACEBOOK, f"https://fb.watch/{segments[0]}/")
        if host != "fb.watch" and segments and any(s in marks for s in segments):
            clean = f"https://www.facebook.com{path}"
            if path == "/watch" and query.get("v"):
                clean += "/?v=" + quote(query["v"][0], safe="")
            return Link(LinkKind.FACEBOOK, clean)
    raise InvalidDetails("link_url", "not_recognised")
