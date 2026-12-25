"""Council email addresses the project owner approved for the enquiry form.

The verified files hold an email only where a stored council page shows one.
``data/council_emails.yaml`` covers the other councils: each entry names the
page the address was seen on. A verified email always wins over this list, and
only approved entries are used.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class CouncilEmailError(Exception):
    """``data/council_emails.yaml`` cannot be read."""


class CouncilEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    council_id: str
    #: "&" is allowed: Glasgow's registrars use one.
    email: str = Field(pattern=r"^[\w.+&-]+@[\w-]+(\.[\w-]+)+$")
    source_url: str = Field(pattern=r"^https?://")
    note: str | None = None
    approved_by: str | None = None
    approved_at: date | None = None

    @property
    def approved(self) -> bool:
        return bool(self.approved_by) and self.approved_at is not None


def load_council_emails(path: Path) -> list[CouncilEmail]:
    """Read the list; a missing file means no extra addresses."""
    if not path.exists():
        return []
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        emails = [CouncilEmail.model_validate(item) for item in raw.get("emails", [])]
    except (yaml.YAMLError, ValidationError, AttributeError) as exc:
        raise CouncilEmailError(f"{path}: {exc}") from exc
    ids = [entry.council_id for entry in emails]
    if repeated := sorted({one for one in ids if ids.count(one) > 1}):
        raise CouncilEmailError(f"{path}: listed more than once: {', '.join(repeated)}")
    return emails


def approved_council_emails(emails: list[CouncilEmail]) -> dict[str, str]:
    """Council id -> address, approved entries only."""
    return {entry.council_id: entry.email for entry in emails if entry.approved}
