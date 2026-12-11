"""The GitHub release update check (no network: fetch is injected)."""

from __future__ import annotations

from sdrscanner import update


def test_parse_version_and_newer():
    assert update.parse_version("v0.6.0") == (0, 6, 0)
    assert update.parse_version("0.10.2") == (0, 10, 2)
    assert update.parse_version("nonsense") == ()
    assert update.is_newer("0.6.0", "0.5.0")
    assert update.is_newer("0.5.1", "0.5.0")
    assert not update.is_newer("0.5.0", "0.5.0")
    assert not update.is_newer("0.4.0", "0.5.0")
    assert not update.is_newer("", "0.5.0")


def test_release_from_json_picks_the_zip_asset():
    data = {
        "tag_name": "v0.6.0", "name": "SDR Scanner 0.6.0",
        "html_url": "https://github.com/x/y/releases/tag/v0.6.0", "body": "notes",
        "draft": False, "prerelease": False,
        "assets": [{"name": "notes.txt", "browser_download_url": "https://x/y/notes.txt"},
                   {"name": "SDRScanner-0.6.0-win64.zip", "browser_download_url": "https://x/y/app.zip"}],
    }
    info = update.release_from_json(data)
    assert info.version == "0.6.0" and info.asset_name.endswith(".zip")
    assert info.asset_url == "https://x/y/app.zip" and info.url.startswith("https://")


def test_release_from_json_rejects_drafts_and_prereleases():
    assert update.release_from_json({"tag_name": "v9", "draft": True}) is None
    assert update.release_from_json({"tag_name": "v9", "prerelease": True}) is None
    assert update.release_from_json({"no": "tag"}) is None


def test_check_returns_only_newer_non_skipped():
    info = update.ReleaseInfo(version="0.6.0", name="n", url="https://x")
    assert update.check("0.5.0", fetch=lambda: info) is info
    assert update.check("0.6.0", fetch=lambda: info) is None            # not newer
    assert update.check("0.5.0", skip="0.6.0", fetch=lambda: info) is None   # skipped
    assert update.check("0.5.0", skip="0.5.0", fetch=lambda: info) is info   # skip is older: still offered
    assert update.check("0.5.0", fetch=lambda: None) is None            # nothing fetched
    assert update.check("0.5.0", fetch=lambda: (_ for _ in ()).throw(RuntimeError())) is None  # never raises
