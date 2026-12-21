"""IndexNow: only new, changed and removed pages are sent after a deploy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from londonrooms.indexnow import (
    ENDPOINT,
    MANIFEST,
    changed_paths,
    load_manifest,
    page_fingerprints,
    public_paths,
    submit,
    write_indexnow_files,
)

PRIVATE = ("/shortlist/",)


def _site(tmp_path: Path) -> Path:
    for path, body in {
        "index.html": "home",
        "rooms/a/index.html": "room a",
        "shortlist/index.html": "private",
        "static/x/index.html": "asset",
    }.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(body, encoding="utf-8")
    return tmp_path


def test_public_paths_match_the_sitemap_rules(tmp_path: Path) -> None:
    assert public_paths(_site(tmp_path), PRIVATE) == ["/", "/rooms/a/"]


def test_build_files_hold_the_key_and_a_fingerprint_per_page(tmp_path: Path) -> None:
    site = _site(tmp_path)
    write_indexnow_files(site, "abc123", PRIVATE)
    assert (site / "abc123.txt").read_text(encoding="utf-8") == "abc123"
    pages = load_manifest(site / MANIFEST)
    assert set(pages) == {"/", "/rooms/a/"}
    assert pages == page_fingerprints(site, PRIVATE)


def test_only_new_changed_and_removed_pages_are_sent() -> None:
    before = {"/": "1", "/rooms/a/": "2", "/rooms/gone/": "3"}
    after = {"/": "1", "/rooms/a/": "changed", "/rooms/new/": "4"}
    assert changed_paths(before, after) == ["/rooms/a/", "/rooms/gone/", "/rooms/new/"]
    assert changed_paths(after, after) == []
    assert changed_paths({}, after) == sorted(after)


def test_a_missing_or_broken_previous_manifest_means_send_everything(tmp_path: Path) -> None:
    assert load_manifest(tmp_path / "missing.json") == {}
    broken = tmp_path / "broken.json"
    broken.write_text("<html>404</html>", encoding="utf-8")
    assert load_manifest(broken) == {}
    broken.write_text("{}", encoding="utf-8")
    assert load_manifest(broken) == {}


def test_submit_sends_host_key_location_and_full_urls() -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    def post(url: str, body: dict[str, Any]) -> int:
        sent.append((url, body))
        return 202

    [result] = submit("https://weddingroomfinder.co.uk/", "abc123", ["/", "/rooms/a/"], post)
    assert result.status == 202 and result.urls == 2
    url, body = sent[0]
    assert url == ENDPOINT
    assert body == {
        "host": "weddingroomfinder.co.uk",
        "key": "abc123",
        "keyLocation": "https://weddingroomfinder.co.uk/abc123.txt",
        "urlList": ["https://weddingroomfinder.co.uk/", "https://weddingroomfinder.co.uk/rooms/a/"],
    }
    json.dumps(body)
