"""Project-wide constants that are not user configuration."""

from __future__ import annotations

#: Official GOV.UK guidance linked from the site (project rule 6: show the
#: council's own wording and point at the official source; no legal advice).
GOV_UK_MARRIAGE_VENUES_URL = "https://www.gov.uk/marriages-civil-partnerships"
GOV_UK_GIVE_NOTICE_URL = "https://www.gov.uk/marriages-civil-partnerships/give-notice"

#: Shown on every published page.
SITE_DISCLAIMER = (
    "This is an independent comparison of information published by London "
    "councils. Fees and rules change: the validity period and 'last verified' "
    "date are shown with every fee. Always confirm details with the council "
    "before booking. Nothing here is legal advice."
)

#: Short note rendered on data tables.
HOW_TO_USE_NOTE = (
    "Every row links to the council page it came from and shows the date it was "
    "last verified. 'Not stated' means the council does not publish that detail; "
    "it is never an estimate."
)
