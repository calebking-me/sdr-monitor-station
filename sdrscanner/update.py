"""Check GitHub for a newer release.

This only ever sends a plain, unauthenticated GET to the public GitHub API with
a generic User-Agent. It never sends anything about the user, the machine or
the configuration. It is strictly a notification: nothing is downloaded or
installed automatically; the user is shown the new version and a link.
"""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

REPO = "calebking-me/sdr-monitor-station"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = "SDRScanner-update-check"         # generic: no user or machine detail
TIMEOUT_S = 6.0
MAX_NOTES = 1200


@dataclass(frozen=True)
class ReleaseInfo:
    version: str                   # tag without a leading "v" (e.g. "0.6.0")
    name: str                      # release title
    url: str                       # the release page to open in a browser
    notes: str = ""                # release body (trimmed)
    asset_url: str = ""            # direct download of the Windows build, if any
    asset_name: str = ""


def parse_version(text: str) -> tuple:
    """A comparable tuple of the leading dotted number in a version string ('v0.6.0' -> (0, 6, 0))."""
    m = re.search(r"\d+(?:\.\d+)*", str(text or ""))
    if not m:
        return ()
    return tuple(int(p) for p in m.group().split("."))


def is_newer(latest: str, current: str) -> bool:
    """True if version string `latest` is strictly newer than `current`."""
    a, b = parse_version(latest), parse_version(current)
    if not a:
        return False
    return a > b


def fetch_latest(url: str = LATEST_URL, timeout: float = TIMEOUT_S) -> Optional[ReleaseInfo]:
    """The latest published (non-draft, non-prerelease) release, or None on any problem."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:   # honours HTTPS_PROXY in the env
            if resp.status != 200:
                return None
            raw = resp.read(512 * 1024)
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None
    return release_from_json(data)


def release_from_json(data: object) -> Optional[ReleaseInfo]:
    """Parse one GitHub "release" object; None if it isn't a usable published release."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name") or data.get("name") or ""
    version = re.sub(r"^[vV]", "", str(tag)).strip()
    if not parse_version(version):
        return None
    asset_url = asset_name = ""
    assets = data.get("assets")
    if isinstance(assets, list):
        for a in assets:
            if not isinstance(a, dict):
                continue
            name = str(a.get("name", ""))
            dl = str(a.get("browser_download_url", ""))
            if name.lower().endswith(".zip") and dl.startswith("https://"):
                asset_url, asset_name = dl, name
                break
    url = str(data.get("html_url") or RELEASES_PAGE)
    if not url.startswith("https://"):
        url = RELEASES_PAGE
    notes = str(data.get("body") or "")[:MAX_NOTES]
    return ReleaseInfo(version=version, name=str(data.get("name") or tag), url=url,
                       notes=notes, asset_url=asset_url, asset_name=asset_name)


def check(current_version: str, skip: str = "", fetch: Callable[[], Optional[ReleaseInfo]] = fetch_latest
          ) -> Optional[ReleaseInfo]:
    """ReleaseInfo if a newer, non-skipped release exists, else None. Never raises."""
    try:
        info = fetch()
    except Exception:
        return None
    if info is None or not is_newer(info.version, current_version):
        return None
    if skip and parse_version(skip) >= parse_version(info.version):
        return None
    return info
