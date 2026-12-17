"""
Style and script links that change whenever the file changes.

A phone or Cloudflare keeps a style file for as long as its web address stays
the same. Adding a short fingerprint of the file's contents to the address
(`portal.css?v=3fa9c2d1`) means every update is fetched at once, with nothing to
remember at update time.
"""

import hashlib
from pathlib import Path

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()

_seen: dict[str, tuple[float, str]] = {}


def _file_for(path: str) -> Path | None:
    found = finders.find(path)
    if found:
        return Path(found)
    root = getattr(settings, "STATIC_ROOT", None)
    if root and (Path(root) / path).is_file():
        return Path(root) / path
    return None


def _fingerprint(path: str) -> str:
    file = _file_for(path)
    if file is None:
        return ""
    stamp = file.stat().st_mtime
    known = _seen.get(path)
    if known and known[0] == stamp:
        return known[1]
    digest = hashlib.md5(file.read_bytes(), usedforsecurity=False).hexdigest()[:8]
    _seen[path] = (stamp, digest)
    return digest


@register.simple_tag
def asset(path: str) -> str:
    """The address of a static file, with its fingerprint: {% asset 'css/portal.css' %}."""
    url = static(path)
    tag = _fingerprint(path)
    return f"{url}?v={tag}" if tag else url
