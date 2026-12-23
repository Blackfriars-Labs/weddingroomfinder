"""Project-wide constants that are not user configuration."""

from __future__ import annotations

#: Official GOV.UK guidance linked from the site (project rule 6: show the
#: council's own wording and point at the official source; no legal advice).
GOV_UK_MARRIAGE_VENUES_URL = "https://www.gov.uk/marriages-civil-partnerships"
GOV_UK_GIVE_NOTICE_URL = "https://www.gov.uk/marriages-civil-partnerships/give-notice"
GOV_UK_PLAN_CEREMONY_URL = "https://www.gov.uk/marriages-civil-partnerships/plan-your-ceremony"
GOV_UK_NOTICE_DOCUMENTS_URL = (
    "https://www.gov.uk/marriages-civil-partnerships/documents-youll-need-to-give-notice"
)
GOV_UK_FROM_ABROAD_URL = (
    "https://www.gov.uk/marriages-civil-partnerships/from-outside-the-uk-or-ireland"
)

#: When the "How civil weddings work" guide was last checked against the
#: GOV.UK pages above. Re-check them and update this when revising the guide.
GUIDE_CHECKED_ON = "18 December 2026"

#: Shown on every published page; ``{councils}`` names the page's region.
SITE_DISCLAIMER_TEMPLATE = (
    "This is an independent comparison of information published by {councils} "
    "councils. Always confirm details with the council before booking. "
    "Nothing here is legal advice."
)
SITE_DISCLAIMER = SITE_DISCLAIMER_TEMPLATE.format(councils="London")
