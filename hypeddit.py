#!/usr/bin/env python3
"""Hypeddit free-download links: found in a song's description, never opened by The Crate itself.

Hypeddit's terms bar any "robot, spider, other automatic device" on its pages without written permission
(hypeddit.com/terms, section 2), and it has no public API. So The Crate only spots the link and shows one
Get free download button: the gate opens in your own browser, you do its steps, and the file comes in through
Downloads (freedl.inbox). Nothing here follows, likes, reposts or reads a Hypeddit page.
"""
import re
import urllib.parse

# hypeddit.com/<artist>/<song>, hypeddit.com/link/<id>, www. or not, with or without https:// in a description
LINK = re.compile(r"(?<![\w.@/-])(?:https?://)?(?:www\.)?hypeddit\.(?:com|co)/[^\s\"'<>)\]]+", re.I)


def is_link(url):
    """True for a Hypeddit page address (any path but the home page)."""
    u = urllib.parse.urlparse(url if "://" in (url or "") else "https://" + (url or ""))
    host = u.netloc.lower().split(":")[0].removeprefix("www.")
    return host in ("hypeddit.com", "hypeddit.co") and u.path.strip("/") != ""


def key(url):
    """The same gate whatever way it was written: "hypeddit.com/artist/song" (no scheme, www., query, case or
    trailing slash), or "" when it isn't a Hypeddit link."""
    if not is_link(url):
        return ""
    u = urllib.parse.urlparse(url if "://" in url else "https://" + url)
    return "hypeddit.com/" + u.path.strip("/").lower()


def find(text):
    """The Hypeddit links in a song's description, in order, each once, as https:// addresses."""
    out, seen = [], set()
    for m in LINK.finditer(text or ""):
        url = m.group(0).rstrip(".,;:!?")
        url = url if re.match(r"https?://", url, re.I) else "https://" + url
        k = key(url)
        if k and k not in seen:
            seen.add(k)
            out.append(url)
    return out
