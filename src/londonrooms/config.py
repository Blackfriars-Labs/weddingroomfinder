"""Runtime configuration, read from environment variables (and an optional ``.env``).

Secrets never live in the repo (project rule 7): the Anthropic key is read from
the environment only.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings loaded from ``LONDONROOMS_*`` environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="LONDONROOMS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Secrets -----------------------------------------------------------
    anthropic_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LONDONROOMS_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    )

    # --- Contact form ------------------------------------------------------
    #: Where the site's contact form posts, e.g. https://api.web3forms.com/submit.
    #: The site has no server: a form service turns each message into an email
    #: to the project owner, whose address is kept by that service and never
    #: appears in this repository or on the site. Unset: no contact form.
    contact_form_url: str | None = None
    #: The form service's public access key (Web3Forms puts it in the page by
    #: design; it can only send to the inbox it was issued for).
    contact_form_access_key: str | None = None
    #: Show the "ask the council if this date is free" form on room pages. Its
    #: messages go to the separate Worker in enquiry/, so turn this on only
    #: once that Worker is live. Off: the calendar links to the council instead.
    enquiry_form: bool = False
    #: Cloudflare Turnstile's site key (public: it is in the page). The robot
    #: check on that form; the form cannot be switched on without it.
    turnstile_site_key: str | None = None
    #: Cloudflare Web Analytics site token (public: it is in every page). Set
    #: only for the published build, so local previews are never counted.
    #: Unset: no analytics.
    analytics_token: str | None = None
    #: IndexNow key (public by design: the site publishes it as /<key>.txt to
    #: prove it owns the key). Lets each deploy tell Bing what changed.
    indexnow_key: str | None = "34d2a5ae2db61796a96d6fb33b7bdff1"
    #: Public address of the site: canonical links, sitemap.xml, robots.txt.
    site_url: str = "https://weddingroomfinder.co.uk"

    # --- Extraction --------------------------------------------------------
    extraction_model: str = Field(
        default="claude-sonnet-5-5",
        validation_alias=AliasChoices("LONDONROOMS_EXTRACTION_MODEL", "EXTRACTION_MODEL"),
    )
    extraction_max_tokens: int = Field(default=8000, ge=1, le=64_000)
    #: Maximum page characters sent to the model. Keeps one huge page from
    #: dominating cost; the truncation is reported in the extraction output.
    extraction_max_page_chars: int = Field(default=60_000, ge=1_000)

    # --- Polite scraping (project rule 5) ----------------------------------
    # Browser-compatible but still explicitly self-identifying, because several
    # council WAFs reject unknown user agents outright (some even answer 404).
    user_agent: str = Field(
        default=(
            "Mozilla/5.0 (compatible; LondonCeremonyRoomCompare/0.1; "
            "+https://weddingroomfinder.co.uk/about/)"
        ),
        min_length=10,
    )
    request_delay_seconds: float = Field(default=2.0, ge=2.0)
    request_timeout_seconds: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=3, ge=0, le=10)

    # --- Storage -----------------------------------------------------------
    data_dir: Path = Path("data")
    raw_dir: Path = Path("data/raw")
    extracted_dir: Path = Path("data/extracted")
    #: Phase 3 without an API key: request/response files for Claude Code to
    #: answer instead of calling the Anthropic API. See londonrooms.inbox.
    extract_inbox_dir: Path = Path("data/extract_inbox")
    verified_dir: Path = Path("data/verified")
    #: The owner's private quest log (`londonrooms quest`); see londonrooms.quest.
    quest_dir: Path = Path("quest")
    site_out_dir: Path = Path("site")
    #: Reviewed building postcodes for the map, and the postcode -> coordinates
    #: cache filled by `londonrooms locations geocode`. See londonrooms.locations.
    locations_path: Path = Path("data/locations.yaml")
    geocode_cache_path: Path = Path("data/geocode.json")
    #: Reviewed room types (statutory / ceremony room / venue hire).
    room_types_path: Path = Path("data/room_types.yaml")
    #: Local copies of room photos and the manifest saying where each came from.
    photos_dir: Path = Path("data/photos")
    facts_dir: Path = Path("data/facts")
    photos_manifest_path: Path = Path("data/photos.json")
    #: Reviewed photos found outside the council pages (see londonrooms.photos).
    photo_sources_path: Path = Path("data/photo_sources.yaml")
    fee_notes_path: Path = Path("data/fee_notes.yaml")
    #: Addresses the enquiry form may write to (see londonrooms.council_emails).
    council_emails_path: Path = Path("data/council_emails.yaml")
    #: Visitors' reviews shown on room pages (see londonrooms.room_reviews).
    reviews_path: Path = Path("data/reviews.yaml")
    schemas_dir: Path = Path("schemas")

    @field_validator("user_agent")
    @classmethod
    def _user_agent_must_be_descriptive(cls, value: str) -> str:
        if "@" not in value and "http" not in value:
            raise ValueError("user_agent must contain a contact email or URL")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton (cached)."""
    return Settings()
