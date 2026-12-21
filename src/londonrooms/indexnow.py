"""IndexNow: tell Bing (and the other engines that share IndexNow) which
pages changed, the moment they are published.

The build writes two public files next to the pages:

* ``<key>.txt``, holding the key, which proves the site owns the key;
* ``indexnow-pages.json``, a fingerprint (SHA-256) of every public page.

Before a deploy the workflow saves the live copy of ``indexnow-pages.json``;
after it, ``londonrooms indexnow`` compares it with the new one and submits
only the pages that are new, changed or gone. Nothing is sent for an
unchanged site.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

#: The shared endpoint: one submission reaches every IndexNow engine.
ENDPOINT = "https://api.indexnow.org/indexnow"
MANIFEST = "indexnow-pages.json"
#: IndexNow accepts up to 10,000 URLs per submission.
BATCH = 10_000


def public_paths(out_dir: Path, private: tuple[str, ...]) -> list[str]:
    """Every page's clean address, as the sitemap lists them."""
    paths = sorted(
        "/" if html.parent == out_dir else f"/{html.parent.relative_to(out_dir).as_posix()}/"
        for html in out_dir.rglob("index.html")
    )
    return [p for p in paths if p not in private and not p.startswith("/static/")]


def page_fingerprints(out_dir: Path, private: tuple[str, ...]) -> dict[str, str]:
    fingerprints = {}
    for path in public_paths(out_dir, private):
        html = out_dir / path.strip("/") / "index.html" if path != "/" else out_dir / "index.html"
        fingerprints[path] = hashlib.sha256(html.read_bytes()).hexdigest()
    return fingerprints


def write_indexnow_files(out_dir: Path, key: str, private: tuple[str, ...]) -> None:
    (out_dir / f"{key}.txt").write_text(key, encoding="utf-8")
    manifest = {"pages": page_fingerprints(out_dir, private)}
    (out_dir / MANIFEST).write_text(json.dumps(manifest, indent=0) + "\n", encoding="utf-8")


def load_manifest(path: Path) -> dict[str, str]:
    """Pages from a saved manifest; empty when the file is missing or not one
    (the first deploy, or an error page saved in its place)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        pages = payload["pages"]
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        return {}
    return {str(k): str(v) for k, v in pages.items()} if isinstance(pages, dict) else {}


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """New, changed and removed pages (a removed page answers 404, which
    tells the engines to drop it)."""
    return sorted(
        {p for p, digest in after.items() if before.get(p) != digest}
        | (before.keys() - after.keys())
    )


@dataclass(frozen=True)
class Submission:
    urls: int
    status: int


def submit(
    site_url: str,
    key: str,
    paths: list[str],
    post: Callable[[str, dict[str, Any]], int] | None = None,
) -> list[Submission]:
    """Send ``paths`` in batches; returns each batch's HTTP status
    (200 or 202 means accepted)."""
    base = site_url.rstrip("/")
    host = httpx.URL(base).host
    send = post or _post
    results = []
    for start in range(0, len(paths), BATCH):
        batch = [base + path for path in paths[start : start + BATCH]]
        body = {"host": host, "key": key, "keyLocation": f"{base}/{key}.txt", "urlList": batch}
        results.append(Submission(len(batch), send(ENDPOINT, body)))
    return results


def _post(url: str, body: dict[str, Any]) -> int:
    response = httpx.post(
        url,
        json=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=30.0,
    )
    return response.status_code
