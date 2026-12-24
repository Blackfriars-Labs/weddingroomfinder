"""Tests for local copies of room photos."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from PIL import Image

from londonrooms.config import Settings
from londonrooms.fetching import PoliteClient
from londonrooms.models import Room
from londonrooms.photos import (
    PhotoError,
    PhotoSource,
    PhotoStore,
    approve_photo_sources,
    fetch_photos,
    import_photo,
    load_photo_sources,
    with_photo_sources,
    write_photo_sources,
    write_web_photos,
)

NOW = datetime(2026, 12, 18, tzinfo=UTC)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        user_agent="LondonCeremonyRoomCompare/0.1 (+https://example.org/contact)",
        request_delay_seconds=2.0,
        request_timeout_seconds=5.0,
    )


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("londonrooms.fetching.time.sleep", lambda _: None)


SMALL = (800, 400)


def _png(size: tuple[int, int] = (2400, 1200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 120, 80)).save(buffer, "PNG")
    return buffer.getvalue()


def _with_image(room: Room, url: str, room_id: str | None = None) -> Room:
    return room.model_copy(update={"image_url": url, "id": room_id or room.id})


def _host(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n", request=request)
    if request.url.path == "/ok.png":
        # Small enough to be stored as downloaded (large ones are shrunk).
        return httpx.Response(200, content=_png(SMALL), headers={"content-type": "image/png"})
    if request.url.path == "/big.png":
        return httpx.Response(200, content=_png(), headers={"content-type": "image/png"})
    if request.url.path == "/challenge.png":
        return httpx.Response(202, text="<html>checking your browser</html>", request=request)
    if request.url.path == "/accepted.png":
        return httpx.Response(202, text="<html>please wait</html>", request=request)
    if request.url.path == "/page.png":
        return httpx.Response(200, text="<html>not an image</html>", request=request)
    return httpx.Response(404, request=request)


def test_fetch_saves_images_and_skips_what_is_not_an_image(
    settings: Settings, tmp_path: Path, room: Room
) -> None:
    rooms = [
        _with_image(room, "https://council.example/ok.png", "r-ok"),
        _with_image(room, "https://council.example/challenge.png", "r-challenge"),
        _with_image(room, "https://council.example/accepted.png", "r-accepted"),
        _with_image(room, "https://council.example/page.png", "r-page"),
        _with_image(room, "https://council.example/private/x.png", "r-robots"),
    ]
    store = PhotoStore(directory=tmp_path / "photos")
    with PoliteClient(settings, transport=httpx.MockTransport(_host)) as client:
        report = fetch_photos(rooms, store, client, now=NOW)
    assert report.saved == ["r-ok"]
    assert report.skipped["r-challenge"] == "bot protection"
    assert report.skipped["r-accepted"] == "HTTP 202"
    assert report.skipped["r-page"].startswith("not an image")
    assert report.skipped["r-robots"] == "robots.txt disallows it"
    entry = store.entries["r-ok"]
    assert (store.directory / entry.file).read_bytes() == _png(SMALL)
    assert entry.source_url == "https://council.example/ok.png"

    manifest = tmp_path / "photos.json"
    store.save(manifest)
    reloaded = PhotoStore.load(manifest, store.directory)
    with PoliteClient(settings, transport=httpx.MockTransport(_host)) as client:
        again = fetch_photos(rooms[:1], reloaded, client, now=NOW)
    assert again.cached == 1 and again.saved == []


def test_a_changed_image_url_is_not_served_from_the_old_copy(
    settings: Settings, tmp_path: Path, room: Room
) -> None:
    store = PhotoStore(directory=tmp_path / "photos")
    first = _with_image(room, "https://council.example/ok.png")
    with PoliteClient(settings, transport=httpx.MockTransport(_host)) as client:
        fetch_photos([first], store, client, now=NOW)
    changed = _with_image(room, "https://council.example/new.png")
    assert store.local_files([first]) == {room.id: f"{room.id}.png"}
    assert store.local_files([changed]) == {}


def test_web_copies_are_resized_webp_and_stale_ones_removed(
    settings: Settings, tmp_path: Path, room: Room
) -> None:
    store = PhotoStore(directory=tmp_path / "photos")
    with PoliteClient(settings, transport=httpx.MockTransport(_host)) as client:
        fetch_photos([_with_image(room, "https://council.example/big.png")], store, client, now=NOW)
    out = tmp_path / "site-photos"
    out.mkdir()
    (out / "gone-room.webp").write_bytes(b"old")
    web = write_web_photos(
        store, store.local_files([_with_image(room, "https://council.example/big.png")]), out
    )
    assert web == {room.id: f"{room.id}.webp"}
    with Image.open(out / web[room.id]) as image:
        assert image.format == "WEBP"
        assert max(image.size) == 1600
    assert not (out / "gone-room.webp").exists()


# --------------------------------------------------------------------------- #
# Reviewed photo sources (data/photo_sources.yaml)
# --------------------------------------------------------------------------- #


def _source(room_id: str, *, approved: bool) -> PhotoSource:
    return PhotoSource(
        room_id=room_id,
        image_url="https://directory.example/photos/room.jpg",
        page_url="https://directory.example/venues/room",
        approved_by="Project owner" if approved else None,
        approved_at=date(2026, 12, 23) if approved else None,
    )


def test_an_approved_photo_source_fills_a_room_with_no_photo(room: Room) -> None:
    bare = room.model_copy(update={"image_url": None})
    [filled] = with_photo_sources([bare], [_source(bare.id, approved=True)])
    assert str(filled.image_url) == "https://directory.example/photos/room.jpg"


def test_an_unapproved_photo_source_is_ignored(room: Room) -> None:
    bare = room.model_copy(update={"image_url": None})
    [kept] = with_photo_sources([bare], [_source(bare.id, approved=False)])
    assert kept.image_url is None


def test_a_council_photo_always_wins_over_a_photo_source(room: Room) -> None:
    council = _with_image(room, "https://council.example/room.jpg")
    [kept] = with_photo_sources([council], [_source(council.id, approved=True)])
    assert str(kept.image_url) == "https://council.example/room.jpg"


def test_photo_sources_round_trip_and_approve(tmp_path: Path) -> None:
    path = tmp_path / "photo_sources.yaml"
    assert load_photo_sources(path) == []
    write_photo_sources(
        path, [_source("a-room", approved=False), _source("b-room", approved=False)]
    )
    [approved] = approve_photo_sources(path, by="Project owner", room_id="b-room")
    assert approved.room_id == "b-room" and approved.approved
    states = {s.room_id: s.approved for s in load_photo_sources(path)}
    assert states == {"a-room": False, "b-room": True}
    with pytest.raises(PhotoError):
        approve_photo_sources(path, by="Project owner", room_id="no-such-room")


def _noisy_png(size: tuple[int, int]) -> bytes:
    """A photo-like PNG: random pixels do not compress, so it is large."""
    import os

    buffer = io.BytesIO()
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(buffer, "PNG")
    return buffer.getvalue()


def test_a_large_photo_is_stored_as_a_smaller_jpeg() -> None:
    from londonrooms.photos import STORE_MAX_SIDE, shrink_image

    big = _noisy_png((2400, 1200))
    smaller = shrink_image(big)
    assert smaller is not None and len(smaller) < len(big)
    with Image.open(io.BytesIO(smaller)) as image:
        assert image.format == "JPEG"
        assert image.size == (STORE_MAX_SIDE, STORE_MAX_SIDE // 2)
    # A small photo is kept exactly as downloaded.
    assert shrink_image(_noisy_png((300, 200))) is None
    assert shrink_image(b"not an image") is None


def test_shrinking_saved_photos_keeps_the_original_fingerprint(tmp_path: Path) -> None:
    from londonrooms.photos import PhotoEntry, shrink_saved_photos

    store = PhotoStore(directory=tmp_path)
    (tmp_path / "r.png").write_bytes(_noisy_png((2000, 1000)))
    store.entries["r"] = PhotoEntry(
        room_id="r",
        source_url="https://council.example/r.png",
        file="r.png",
        content_type="image/png",
        sha256="abc",
        bytes=123,
        fetched_at=NOW,
    )
    [(room_id, before, after)] = shrink_saved_photos(store)
    entry = store.entries["r"]
    assert (room_id, entry.file, entry.resized_to) == ("r", "r.jpg", 1600)
    assert (entry.sha256, entry.bytes) == ("abc", 123)
    assert not (tmp_path / "r.png").exists() and after < before
    assert shrink_saved_photos(store) == []  # already done


def test_a_picture_from_a_document_is_saved_under_the_documents_address(
    room: Room, tmp_path: Path
) -> None:
    pdf = "https://council.example/brochure.pdf#page=3"
    store = PhotoStore(directory=tmp_path)
    entry = import_photo(
        _with_image(room, pdf), _png(SMALL), store, note="From page 3 of the brochure.", now=NOW
    )
    assert entry.source_url == pdf and entry.note == "From page 3 of the brochure."
    assert store.local_files([_with_image(room, pdf)]) == {room.id: entry.file}


def test_a_picture_is_only_imported_for_a_room_with_an_approved_source(
    room: Room, tmp_path: Path
) -> None:
    store = PhotoStore(directory=tmp_path)
    with pytest.raises(PhotoError):
        import_photo(room.model_copy(update={"image_url": None}), _png(SMALL), store, note="x")
    with pytest.raises(PhotoError):
        import_photo(
            _with_image(room, "https://council.example/a.pdf"), b"not a picture", store, note="x"
        )
    assert store.entries == {}
