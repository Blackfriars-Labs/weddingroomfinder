"""The room page's calendar, and its "ask the council" form."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_site import registry, verified_dir  # noqa: F401  (fixtures)

from londonrooms.council_emails import (
    CouncilEmailError,
    approved_council_emails,
    load_council_emails,
)
from londonrooms.models import CouncilFact
from londonrooms.registry import Registry, load_registry
from londonrooms.review import load_verified
from londonrooms.site import ENQUIRY_DIRECTORY, SiteError, build_site

EMAIL = "ceremonies@council.example"
SITE_KEY = "test-site-key"


@pytest.fixture
def with_email(verified_dir: Path) -> Path:  # noqa: F811
    path = next(iter(sorted(verified_dir.glob("*.json"))))
    data = json.loads(path.read_text(encoding="utf-8"))
    meta = data["rooms"][0]["meta"]
    fact = CouncilFact.model_validate(
        {
            "id": "test-email",
            "authority_id": data["authority_id"],
            "fact": "email",
            "label": "Ceremonies",
            "value": EMAIL,
            "source_url": "https://www.council.example/weddings",
            "source_snippet": f"Email {EMAIL}",
            "fetched_at": datetime(2026, 12, 1, tzinfo=UTC).isoformat(),
            "meta": meta,
        }
    )
    data["council_facts"] = [fact.model_dump(mode="json")]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_verified(verified_dir, path.stem).council_facts
    return verified_dir


def _room_pages(out: Path) -> list[str]:
    return [p.read_text(encoding="utf-8") for p in (out / "rooms").glob("*/index.html")]


def test_every_room_page_has_the_calendar_and_says_it_is_not_availability(
    verified_dir: Path,  # noqa: F811
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    build_site(verified_dir, registry, tmp_path / "site")
    pages = _room_pages(tmp_path / "site")
    assert pages
    for page in pages:
        assert 'id="calendar"' in page
        assert "This does not show which dates are free" in page
        assert "static/calendar.js" in page


def test_the_form_is_off_by_default(
    with_email: Path,
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(with_email, registry, out)
    assert not any('id="enquiry-form"' in page for page in _room_pages(out))
    assert not (out / ENQUIRY_DIRECTORY).exists()
    assert "ask-a-council" not in (out / "privacy" / "index.html").read_text(encoding="utf-8")


def test_the_form_asks_only_councils_with_an_approved_email(
    with_email: Path,
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(with_email, registry, out, enquiry_form=True, turnstile_site_key=SITE_KEY)
    directory = json.loads((out / ENQUIRY_DIRECTORY).read_text(encoding="utf-8"))
    assert directory
    assert {room["email"] for room in directory.values()} == {EMAIL}
    for page in (out / "rooms").glob("*/index.html"):
        shown = 'id="enquiry-form"' in page.read_text(encoding="utf-8")
        assert shown == (page.parent.name in directory)
    privacy = (out / "privacy" / "index.html").read_text(encoding="utf-8")
    assert 'id="ask-a-council"' in privacy
    assert "the site does not know who you are" not in privacy
    assert "legitimate interests" in privacy
    assert "never keeps your" not in privacy  # Resend keeps sent emails for 30 days

    build_site(with_email, registry, out)  # switched off again: nothing lingers
    assert not (out / ENQUIRY_DIRECTORY).exists()


def test_the_form_never_goes_out_without_its_robot_check(
    with_email: Path,
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    with pytest.raises(SiteError, match="robot check"):
        build_site(with_email, registry, out, enquiry_form=True)
    host = "https://challenges.cloudflare.com"
    build_site(with_email, registry, out)
    assert host not in (out / "_headers").read_text(encoding="utf-8")
    build_site(with_email, registry, out, enquiry_form=True, turnstile_site_key=SITE_KEY)
    policy = (out / "_headers").read_text(encoding="utf-8")
    assert f"script-src 'self' {host}" in policy
    assert f"frame-src {host}" in policy
    pages = [page for page in _room_pages(out) if 'id="enquiry-form"' in page]
    assert pages
    assert all(f'data-turnstile="{SITE_KEY}"' in page for page in pages)
    assert all("can reply to you directly." in page for page in pages)
    assert all(page.count('<a href="#calendar">Pick a date') == 2 for page in pages)
    assert all('id="enquiry-sent" tabindex="-1" hidden' in page for page in pages)


def test_without_an_approved_email_the_calendar_links_to_the_council(
    verified_dir: Path,  # noqa: F811
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(verified_dir, registry, out, enquiry_form=True, turnstile_site_key=SITE_KEY)
    for page in _room_pages(out):
        assert 'id="enquiry-form"' not in page
        assert "Check this date with" in page


def _emails_file(path: Path, *rows: str) -> Path:
    path.write_text("emails:\n" + "".join(f"- {{{row}}}\n" for row in rows), encoding="utf-8")
    return path


def test_the_owners_list_fills_gaps_but_never_replaces_a_verified_email(
    with_email: Path,
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    ids = [
        json.loads(p.read_text(encoding="utf-8"))["authority_id"]
        for p in sorted(with_email.glob("*.json"))
    ]
    path = _emails_file(
        tmp_path / "emails.yaml",
        *(
            f"council_id: {one}, email: listed@council.example, source_url: 'https://c.example/',"
            " approved_by: Project owner, approved_at: 2026-12-25"
            for one in ids
        ),
    )
    out = tmp_path / "site"
    build_site(
        with_email,
        registry,
        out,
        enquiry_form=True,
        turnstile_site_key=SITE_KEY,
        council_emails=load_council_emails(path),
    )
    directory = json.loads((out / ENQUIRY_DIRECTORY).read_text(encoding="utf-8"))
    for room in directory.values():
        expected = EMAIL if room["council_id"] == ids[0] else "listed@council.example"
        assert room["email"] == expected
    assert set(directory) == {p.parent.name for p in (out / "rooms").glob("*/index.html")}


def test_only_approved_addresses_are_used_and_bad_files_are_refused(tmp_path: Path) -> None:
    source = "source_url: 'https://c.example/'"
    path = _emails_file(
        tmp_path / "emails.yaml",
        f"council_id: a, email: a&b@c.example, {source}, approved_by: Project owner,"
        " approved_at: 2026-12-25",
        f"council_id: b, email: b@c.example, {source}",
    )
    assert approved_council_emails(load_council_emails(path)) == {"a": "a&b@c.example"}
    assert load_council_emails(tmp_path / "none.yaml") == []
    for rows in (
        ["council_id: a, email: a@c.example"],
        [f"council_id: a, email: not an address, {source}"],
        [f"council_id: a, email: a@c.example, {source}"] * 2,
    ):
        with pytest.raises(CouncilEmailError):
            load_council_emails(_emails_file(tmp_path / "bad.yaml", *rows))


def test_the_real_list_names_known_councils() -> None:
    entries = load_council_emails(Path("data/council_emails.yaml"))
    known = {authority.id for authority in load_registry(Path("data/authorities.yaml")).authorities}
    assert entries
    assert {entry.council_id for entry in entries} <= known
