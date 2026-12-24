"""Local copies of room photos, so the site does not depend on council hosts.

Each verified room's ``image_url`` is fetched politely (robots.txt, per-host
delay) and stored under ``data/photos/`` with a manifest in
``data/photos.json`` recording where every file came from and when (project
rule 2: every data point traceable). A photo is only saved when the host
returns the image itself to an ordinary request: a bot check, an error or a
non-image response is recorded as skipped and the site keeps linking to the
original URL. Nothing here tries to get past bot protection.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, HttpUrl, ValidationError

from londonrooms.fetching import PoliteClient
from londonrooms.models import Room

#: Content types saved, with the file extension used for each.
IMAGE_EXTENSIONS: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
}

#: Larger files are skipped: a page photo should never be this big.
MAX_PHOTO_BYTES = 15 * 1024 * 1024


class PhotoError(ValueError):
    """Raised for an unreadable photo manifest."""


class PhotoEntry(BaseModel):
    """One saved photo: which room, where it came from, which local file."""

    model_config = ConfigDict(extra="forbid")

    room_id: str
    source_url: str
    file: str
    content_type: str
    sha256: str
    bytes: int
    fetched_at: datetime
    #: How the photo was obtained when it was not fetched by us (for example,
    #: taken from a page the project owner saved from their browser).
    note: str | None = None
    #: Set when ``file`` is a smaller JPEG copy (longest side at most this many
    #: pixels) of the image as downloaded, which ``sha256`` and ``bytes``
    #: still describe.
    resized_to: int | None = None


@dataclass
class PhotoStore:
    """The manifest plus the folder holding the files."""

    directory: Path
    entries: dict[str, PhotoEntry] = field(default_factory=dict)

    @classmethod
    def load(cls, manifest: Path, directory: Path) -> PhotoStore:
        if not manifest.exists():
            return cls(directory=directory)
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            entries = [PhotoEntry.model_validate(item) for item in raw.get("photos", [])]
        except (json.JSONDecodeError, ValidationError, AttributeError) as exc:
            raise PhotoError(f"{manifest}: {exc}") from exc
        return cls(directory=directory, entries={e.room_id: e for e in entries})

    def save(self, manifest: Path) -> None:
        payload = {
            "photos": [self.entries[key].model_dump(mode="json") for key in sorted(self.entries)]
        }
        manifest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def current(self, room_id: str, image_url: str | None) -> PhotoEntry | None:
        """The saved photo for a room, if it is still the room's published image."""
        entry = self.entries.get(room_id)
        if entry is None or image_url is None or entry.source_url != image_url:
            return None
        if not (self.directory / entry.file).is_file():
            return None
        return entry

    def local_files(self, rooms: list[Room]) -> dict[str, str]:
        """room id -> file name, for rooms whose current image is saved locally."""
        result: dict[str, str] = {}
        for room in rooms:
            image_url = str(room.image_url) if room.image_url is not None else None
            entry = self.current(room.id, image_url)
            if entry is not None:
                result[room.id] = entry.file
        return result


# --------------------------------------------------------------------------- #
# Reviewed photo sources for rooms whose council page shows no photo
# --------------------------------------------------------------------------- #


class PhotoSource(BaseModel):
    """A photo found elsewhere for a room whose verified record has none.

    Lives in ``data/photo_sources.yaml``: the image, the page it appears on
    (credited on the room page as the photo's source), and the reviewer's
    approval. Only approved entries are used, and only for rooms whose own
    record has no ``image_url``: a council's photo always wins.
    """

    model_config = ConfigDict(extra="forbid")

    room_id: str
    image_url: HttpUrl
    page_url: HttpUrl
    note: str | None = None
    # Shown beside the source link when the licence asks for attribution,
    # e.g. "Richard Kelly, CC BY 4.0" for a Wikimedia Commons photo.
    credit: str | None = None
    approved_by: str | None = None
    approved_at: date | None = None

    @property
    def approved(self) -> bool:
        return bool(self.approved_by) and self.approved_at is not None


def load_photo_sources(path: Path) -> list[PhotoSource]:
    """Read ``data/photo_sources.yaml``; a missing file means no extra photos."""
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return [PhotoSource.model_validate(item) for item in raw.get("photos", [])]
    except (yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise PhotoError(f"{path}: {exc}") from exc


def write_photo_sources(path: Path, sources: list[PhotoSource]) -> None:
    # A photo with no author credit (a council or directory photo) leaves the
    # field out, so older entries keep their shape.
    payload = {
        "photos": [
            source.model_dump(mode="json", exclude={"credit"} if source.credit is None else None)
            for source in sources
        ]
    }
    path.write_text(
        "# Photos found outside the council pages, for rooms whose verified record has\n"
        "# none. Each names the page it appears on; only approved entries are used.\n"
        + yaml.safe_dump(payload, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )


def approve_photo_sources(
    path: Path, *, by: str, room_id: str | None = None, approve_all: bool = False
) -> list[PhotoSource]:
    """Approve one room's photo source, or every pending one."""
    sources = load_photo_sources(path)
    approved: list[PhotoSource] = []
    updated: list[PhotoSource] = []
    for source in sources:
        if not source.approved and (approve_all or source.room_id == room_id):
            source = source.model_copy(update={"approved_by": by, "approved_at": date.today()})
            approved.append(source)
        updated.append(source)
    if room_id is not None and not approved:
        raise PhotoError(f"no pending photo source for room '{room_id}'")
    write_photo_sources(path, updated)
    return approved


def approved_photo_sources(sources: list[PhotoSource]) -> dict[str, PhotoSource]:
    """room id -> its approved photo source."""
    return {source.room_id: source for source in sources if source.approved}


def with_photo_sources(rooms: list[Room], sources: list[PhotoSource]) -> list[Room]:
    """Give each room without a photo its approved photo source's image, if any."""
    approved = approved_photo_sources(sources)
    return [
        room.model_copy(update={"image_url": approved[room.id].image_url})
        if room.image_url is None and room.id in approved
        else room
        for room in rooms
    ]


@dataclass
class PhotoReport:
    saved: list[str] = field(default_factory=list)
    cached: int = 0
    #: room id -> why the photo was not saved (it stays linked to the original).
    skipped: dict[str, str] = field(default_factory=dict)


def fetch_photos(
    rooms: list[Room],
    store: PhotoStore,
    client: PoliteClient,
    *,
    force: bool = False,
    now: datetime | None = None,
) -> PhotoReport:
    """Save a local copy of each room's photo that is not saved yet."""
    report = PhotoReport()
    store.directory.mkdir(parents=True, exist_ok=True)
    for room in rooms:
        if room.image_url is None:
            continue
        url = str(room.image_url)
        if not force and store.current(room.id, url) is not None:
            report.cached += 1
            continue
        result = client.get(url)
        if result.blocked_by_robots:
            report.skipped[room.id] = "robots.txt disallows it"
            continue
        if result.blocked_by_bot_protection:
            report.skipped[room.id] = "bot protection"
            continue
        if result.error is not None:
            report.skipped[room.id] = result.error
            continue
        if result.status_code != 200:
            # 202 and similar are typically a bot check page, not the image.
            report.skipped[room.id] = f"HTTP {result.status_code}"
            continue
        extension = IMAGE_EXTENSIONS.get(result.content_type or "")
        if extension is None or not result.content:
            report.skipped[room.id] = f"not an image ({result.content_type or 'unknown type'})"
            continue
        if len(result.content) > MAX_PHOTO_BYTES:
            report.skipped[room.id] = f"too large ({len(result.content):,} bytes)"
            continue
        smaller = shrink_image(result.content)
        file_name = f"{room.id}.{'jpg' if smaller is not None else extension}"
        for old in store.directory.glob(f"{room.id}.*"):
            old.unlink()
        (store.directory / file_name).write_bytes(smaller or result.content)
        store.entries[room.id] = PhotoEntry(
            room_id=room.id,
            source_url=url,
            file=file_name,
            content_type=result.content_type or "",
            sha256=hashlib.sha256(result.content).hexdigest(),
            bytes=len(result.content),
            fetched_at=now or datetime.now(UTC),
            resized_to=STORE_MAX_SIDE if smaller is not None else None,
        )
        report.saved.append(room.id)
    return report


#: Pillow's format name -> the content type saved for an imported picture.
_IMPORT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}


def import_photo(
    room: Room,
    content: bytes,
    store: PhotoStore,
    *,
    note: str,
    now: datetime | None = None,
) -> PhotoEntry:
    """Save a picture supplied by hand as ``room``'s local photo.

    For a photo that has no address of its own, such as a picture inside a
    council PDF: the room's approved photo source names the document, and the
    saved copy is recorded under that address, with ``note`` saying how the
    picture was taken from it. The room must already have that image_url (an
    approved photo source), so nothing unreviewed reaches the site.
    """
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    if room.image_url is None:
        raise PhotoError(f"{room.id}: no approved photo source names this picture's document")
    try:
        with Image.open(BytesIO(content)) as image:
            content_type = _IMPORT_TYPES.get(image.format or "")
    except (UnidentifiedImageError, OSError) as exc:
        raise PhotoError(f"{room.id}: not an image ({exc})") from exc
    if content_type is None:
        raise PhotoError(f"{room.id}: save the picture as JPEG or PNG first")
    if len(content) > MAX_PHOTO_BYTES:
        raise PhotoError(f"{room.id}: too large ({len(content):,} bytes)")
    store.directory.mkdir(parents=True, exist_ok=True)
    smaller = shrink_image(content)
    file_name = f"{room.id}.{'jpg' if smaller is not None else IMAGE_EXTENSIONS[content_type]}"
    for old in store.directory.glob(f"{room.id}.*"):
        old.unlink()
    (store.directory / file_name).write_bytes(smaller or content)
    entry = PhotoEntry(
        room_id=room.id,
        source_url=str(room.image_url),
        file=file_name,
        content_type=content_type,
        sha256=hashlib.sha256(content).hexdigest(),
        bytes=len(content),
        fetched_at=now or datetime.now(UTC),
        note=note,
        resized_to=STORE_MAX_SIDE if smaller is not None else None,
    )
    store.entries[room.id] = entry
    return entry


#: Saved photos are kept no larger than the biggest copy the site publishes
#: (WEB_MAX_SIDE), as JPEG: a large download is shrunk before it is stored.
STORE_MAX_SIDE = 1600
STORE_QUALITY = 88
#: Smaller files are kept exactly as downloaded.
SHRINK_ABOVE_BYTES = 400 * 1024


def shrink_image(content: bytes) -> bytes | None:
    """A JPEG copy of an image, its longest side at most STORE_MAX_SIDE; None
    when the image is already small enough (or cannot be read)."""
    from io import BytesIO

    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(BytesIO(content)) as image:
            if max(image.size) <= STORE_MAX_SIDE and len(content) <= SHRINK_ABOVE_BYTES:
                return None
            frame = ImageOps.exif_transpose(image)
            if frame.mode in ("RGBA", "LA", "P"):
                rgba = frame.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                frame = flat
            frame = frame.convert("RGB")
            frame.thumbnail((STORE_MAX_SIDE, STORE_MAX_SIDE), Image.Resampling.LANCZOS)
            out = BytesIO()
            frame.save(out, "JPEG", quality=STORE_QUALITY, optimize=True, progressive=True)
    except (UnidentifiedImageError, OSError):
        return None
    smaller = out.getvalue()
    return smaller if len(smaller) < len(content) else None


def shrink_saved_photos(store: PhotoStore) -> list[tuple[str, int, int]]:
    """Shrink the saved photos that are larger than needed (see shrink_image).
    Returns (room id, bytes before, bytes after) for each one shrunk."""
    shrunk = []
    for room_id, entry in sorted(store.entries.items()):
        path = store.directory / entry.file
        if entry.resized_to is not None or not path.is_file():
            continue
        before = path.read_bytes()
        smaller = shrink_image(before)
        if smaller is None:
            continue
        new_path = path.with_suffix(".jpg")
        path.unlink()
        new_path.write_bytes(smaller)
        store.entries[room_id] = entry.model_copy(
            update={"file": new_path.name, "resized_to": STORE_MAX_SIDE}
        )
        shrunk.append((room_id, len(before), len(smaller)))
    return shrunk


#: Web copies: longest side and WebP quality.
WEB_MAX_SIDE = 1600
WEB_QUALITY = 80
#: Longest side of the small copy used in tables, cards and map pop-ups, which
#: show a photo at most ~360px wide (720 device pixels on a 2x screen).
THUMB_MAX_SIDE = 720
#: Sub-folder of the web photos folder holding the small copies.
THUMB_DIR = "thumbs"
#: Link previews (WhatsApp, Facebook, iMessage...): JPEG, which every app
#: reads, cropped to the 1.91:1 shape they show.
SHARE_DIR = "share"
SHARE_SIZE = (1200, 630)
SHARE_QUALITY = 82


def write_web_photos(store: PhotoStore, files: dict[str, str], out_dir: Path) -> dict[str, str]:
    """Write a web-sized WebP of each saved photo into ``out_dir``.

    Returns room id -> web file name. Existing up-to-date copies are reused and
    copies for rooms no longer published are removed. A file Pillow cannot read
    is left out, so the room falls back to the original URL.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    out_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir = out_dir / THUMB_DIR
    share_dir = out_dir / SHARE_DIR
    thumbs_dir.mkdir(exist_ok=True)
    share_dir.mkdir(exist_ok=True)
    result: dict[str, str] = {}
    for room_id, file_name in files.items():
        source = store.directory / file_name
        targets = [
            out_dir / f"{room_id}.webp",
            thumbs_dir / f"{room_id}.webp",
            share_dir / f"{room_id}.jpg",
        ]
        stale = [t for t in targets if not t.exists() or t.stat().st_mtime < source.stat().st_mtime]
        if stale:
            try:
                with Image.open(source) as image:
                    image.seek(0)  # first frame of an animated GIF/WebP
                    frame = image.convert("RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB")
                    for target, side in zip(
                        targets[:2], (WEB_MAX_SIDE, THUMB_MAX_SIDE), strict=True
                    ):
                        copy = frame.copy()
                        copy.thumbnail((side, side))
                        copy.save(target, "WEBP", quality=WEB_QUALITY, method=4)
                    # Cropped, never stretched; JPEG has no transparency.
                    share = ImageOps.fit(frame.convert("RGB"), SHARE_SIZE, Image.Resampling.LANCZOS)
                    share.save(targets[2], "JPEG", quality=SHARE_QUALITY, optimize=True)
            except (OSError, UnidentifiedImageError):
                continue
        result[room_id] = targets[0].name
    for folder, pattern in ((out_dir, "*.webp"), (thumbs_dir, "*.webp"), (share_dir, "*.jpg")):
        for old in folder.glob(pattern):
            if old.stem not in result:
                old.unlink()
    return result
