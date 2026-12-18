# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN (Philippine Amateur Radio Emergency Data Network) / DW1IRF
"""New-version check (v0.9.96), like VARA FM's "new version available".

Asks GitHub for the latest release of PAREDN/sara-fm. Nothing is sent but a
plain HTTPS request (with SARA FM's version in the User-Agent); no callsign,
no settings. With no internet -- an AREDN-only site, a go-kit in the field --
it simply finds nothing.

Each source answers with JSON: GitHub's release format ("tag_name",
"html_url"), or a plain {"version": "0.9.96", "url": "..."} for a file kept
on another web site. The first source that answers wins.

Note: the GitHub API only answers for a PUBLIC repository.

v0.9.234 (DW1IRF): "just upload the latest version on our dx1prd.org website
and then SARA FM ... provide a download link in the app". dx1prd.org is asked
first, for a small file kept next to the installer:

    https://dx1prd.org/downloads/sara-fm/latest.json
    {"version": "0.9.234",
     "url": "https://dx1prd.org/downloads/sara-fm/SARA-FM-Setup-0.9.234.exe",
     "notes": "VARA FM on the Raspberry Pi; webmail SARA/VARA switch"}

"url" is what the link in SARA FM opens: the installer itself (the browser
downloads it) or a page. Only an https link on dx1prd.org or github.com is
followed. Anything else -- a typo, or a file someone changed -- opens the
downloads page instead, so the app never sends a volunteer to a stranger's
download.
"""
from __future__ import annotations

import json
import re
import urllib.request

REPO = "PAREDN/sara-fm"
DOWNLOAD_PAGE = "https://dx1prd.org/downloads/sara-fm/"
RELEASES_PAGE = DOWNLOAD_PAGE          # where "Downloads:" and a bad link point
SOURCES = [DOWNLOAD_PAGE + "latest.json",
           f"https://api.github.com/repos/{REPO}/releases/latest"]
TRUSTED_HOSTS = ("dx1prd.org", "github.com")


class Answer(tuple):
    """(version, url) -- compares as the pair; .notes holds the file's short note."""
    def __new__(cls, version, url, notes=""):
        obj = super().__new__(cls, (version, url))
        obj.notes = notes
        return obj


def trusted(url: str) -> bool:
    """An https link on dx1prd.org or github.com (or a name under them)."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str(url))
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in TRUSTED_HOSTS)


def parse(v: str) -> tuple:
    """'sara-fm-0.9.95' / 'v0.9.96' / '0.9.96' / '1.0' -> (0, 9, 96) / (1, 0)."""
    m = re.search(r"(\d+(?:\.\d+)+)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def short(v: str) -> str:
    p = parse(v)
    return ".".join(str(x) for x in p) if p else (v or "?")


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse(candidate), parse(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def read_answer(data: dict):
    """-> (version, page url) or None."""
    if not isinstance(data, dict):
        return None
    if data.get("draft") or data.get("prerelease"):
        return None
    ver = data.get("tag_name") or data.get("version")
    if not ver or not parse(str(ver)):
        return None
    url = str(data.get("html_url") or data.get("url") or RELEASES_PAGE)
    if not trusted(url):
        url = RELEASES_PAGE
    notes = data.get("notes") if isinstance(data.get("notes"), str) else ""
    return Answer(str(ver), url, " ".join(notes.split())[:200])


def latest(timeout: float = 8.0, sources=None, opener=None):
    """(version, page url) of the newest release, or None."""
    from ofdm_core import VERSION
    for url in (sources or SOURCES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"SARA-FM/{short(VERSION)}",
                                                       "Accept": "application/vnd.github+json"})
            with (opener or urllib.request.urlopen)(req, timeout=timeout) as r:
                ans = read_answer(json.loads(r.read(200_000).decode("utf-8", "replace")))
            if ans:
                return ans
        except Exception:
            continue
    return None
