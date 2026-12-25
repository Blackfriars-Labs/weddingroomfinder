"""Visitors' reviews: the approved list, and what room pages show of it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_site import registry, verified_dir  # noqa: F401  (fixtures)

from londonrooms.models import Room
from londonrooms.registry import Registry
from londonrooms.review import load_verified
from londonrooms.room_reviews import (
    RoomReview,
    RoomReviewError,
    load_room_reviews,
    room_ratings,
)
from londonrooms.site import ContactForm, build_site

ROOT = Path(__file__).resolve().parents[1]


def _review(room_id: str = "a-room", **changes: object) -> RoomReview:
    values: dict[str, object] = {
        "room_id": room_id,
        "stars": 4,
        "who": "couple",
        "ceremony": "2026-05",
        "text": "Bright room, kind registrars.",
        "received_at": date(2026, 12, 1),
        "approved_by": "Project owner",
        "approved_at": date(2026, 12, 2),
    }
    return RoomReview.model_validate(values | changes)


def test_the_average_counts_approved_reviews_only_and_rounds_halves_up() -> None:
    def average(*stars: int) -> str:
        return room_ratings([_review(stars=n) for n in stars])["a-room"].average

    assert average(5, 4) == "4.5"
    assert average(4, 4) == "4"
    assert average(5, 4, 4, 4) == "4.3"  # 4.25
    ratings = room_ratings([_review(stars=5), _review(stars=1, approved_at=None)])
    assert (ratings["a-room"].count, ratings["a-room"].average) == (1, "5")
    assert room_ratings([_review(approved_by=None)]) == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"stars": 0},
        {"stars": 6},
        {"stars": 4.5},
        {"who": "owner"},
        {"ceremony": "2027-01"},  # after the review
        {"text": "See https://spam.example"},
        {"text": "Write to me@example.org"},
        {"text": "Call 020 7946 0000 for tips"},
        {"name": "Someone"},  # no names are kept
    ],
)
def test_a_review_that_breaks_the_rules_is_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _review(**changes)


def test_ordinary_numbers_are_not_mistaken_for_a_phone_number() -> None:
    _review(text="We had 100 guests, paid £1,050 and started at 10:30 on 12 05 2026.")


def test_the_projects_own_list_is_valid_and_names_known_rooms(tmp_path: Path) -> None:
    reviews = load_room_reviews(ROOT / "data" / "reviews.yaml")
    verified = ROOT / "data" / "verified"
    known = {
        r.id for path in verified.glob("*.json") for r in load_verified(verified, path.stem).rooms
    }
    assert {one.room_id for one in reviews} <= known
    assert load_room_reviews(tmp_path / "missing.yaml") == []
    (tmp_path / "bad.yaml").write_text("reviews: [{room_id: x}]", encoding="utf-8")
    with pytest.raises(RoomReviewError):
        load_room_reviews(tmp_path / "bad.yaml")


def test_a_room_page_shows_its_reviews_and_the_form(
    verified_dir: Path,  # noqa: F811
    registry: Registry,  # noqa: F811
    room: Room,
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    reviews = [
        _review(room.id, stars=5, text="Lovely <b>light</b>."),
        _review(room.id, who="guest", received_at=date(2026, 12, 3)),
        _review(room.id, text="Not approved yet.", approved_at=None),
    ]
    contact = ContactForm("https://api.web3forms.com/submit", "public-key-123")
    build_site(verified_dir, registry, out, reviews=reviews, contact=contact)
    page = (out / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    details, below = page.split('id="reviews"')
    assert "4.5 out of 5 · 2 reviews" in details
    assert details.index(">Days<") < details.index(">Reviews<")
    assert below.index("Guest, May 2026") < below.index("Married here, May 2026")  # latest first
    assert "Lovely &lt;b&gt;light&lt;/b&gt;." in below and "Not approved yet." not in page
    form = below.split('id="review-form"')[1].split("</form>")[0]
    assert f'name="room_id" value="{room.id}"' in form and 'name="botcheck"' in form
    # No name, email or other contact details are asked for.
    assert 'name="name"' not in form and 'name="email"' not in form and 'type="email"' not in form
    assert "never a reason to leave a review out" in (out / "reviews" / "index.html").read_text(
        encoding="utf-8"
    )
    assert 'id="reviews"' in (out / "privacy" / "index.html").read_text(encoding="utf-8")


def test_a_room_without_reviews_says_so_and_without_a_form_service_offers_none(
    verified_dir: Path,  # noqa: F811
    registry: Registry,  # noqa: F811
    room: Room,
    tmp_path: Path,
) -> None:
    build_site(verified_dir, registry, tmp_path / "site")
    page = (tmp_path / "site" / "rooms" / room.id / "index.html").read_text(encoding="utf-8")
    assert '<a href="#reviews">No reviews yet</a>' in page
    assert "review-form" not in page and "static/reviews.js" not in page
