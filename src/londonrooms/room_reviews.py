"""Visitors' reviews of ceremony rooms (``data/reviews.yaml``).

Reviews reach the project owner by email from the form on each room page. Only
the ones they approve are shown. The average is worked out here from those
reviews, never typed in. (:mod:`londonrooms.review` is something else: the
owner's check of extracted council data.)
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

#: Links, email addresses and phone numbers: never published in a review.
_CONTACT_DETAILS = re.compile(r"https?:|www\.|\S@\S+\.\S|(?:\+44|\b0)(?:[\s()-]*\d){9,10}\b", re.I)


class RoomReviewError(Exception):
    """``data/reviews.yaml`` cannot be read."""


class RoomReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    room_id: str
    stars: int = Field(ge=1, le=5, strict=True)
    who: Literal["couple", "guest"]
    ceremony: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")
    text: str = Field(min_length=1, max_length=2000)
    received_at: date
    approved_by: str | None = None
    approved_at: date | None = None

    @field_validator("text")
    @classmethod
    def _no_contact_details(cls, text: str) -> str:
        if _CONTACT_DETAILS.search(text):
            raise ValueError("a review cannot contain a link, an email address or a phone number")
        return text.strip()

    @model_validator(mode="after")
    def _ceremony_has_happened(self) -> RoomReview:
        if self.ceremony > f"{self.received_at:%Y-%m}":
            raise ValueError("the ceremony is later than the review")
        return self

    @property
    def approved(self) -> bool:
        return bool(self.approved_by) and self.approved_at is not None

    @property
    def ceremony_month(self) -> str:
        """``May 2026``."""
        return f"{date.fromisoformat(self.ceremony + '-01'):%B %Y}"


@dataclass(frozen=True)
class RoomRating:
    """A room's approved reviews, latest first."""

    reviews: tuple[RoomReview, ...]

    @property
    def count(self) -> int:
        return len(self.reviews)

    @property
    def average(self) -> str:
        """To one decimal, halves up: ``4.5``, or ``4`` when it is exact."""
        mean = Decimal(sum(one.stars for one in self.reviews)) / self.count
        return str(mean.quantize(Decimal("0.1"), ROUND_HALF_UP)).removesuffix(".0")


def load_room_reviews(path: Path) -> list[RoomReview]:
    """Read the list; a missing file means no reviews."""
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return [RoomReview.model_validate(item) for item in raw.get("reviews") or []]
    except (yaml.YAMLError, ValidationError, AttributeError, TypeError) as exc:
        raise RoomReviewError(f"{path}: {exc}") from exc


def room_ratings(reviews: Iterable[RoomReview]) -> dict[str, RoomRating]:
    """Room id -> its approved reviews."""
    by_room: dict[str, list[RoomReview]] = defaultdict(list)
    for one in reviews:
        if one.approved:
            by_room[one.room_id].append(one)
    return {
        room_id: RoomRating(tuple(sorted(found, key=lambda r: r.received_at, reverse=True)))
        for room_id, found in by_room.items()
    }
