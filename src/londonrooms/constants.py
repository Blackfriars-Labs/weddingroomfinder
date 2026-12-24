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

# Scotland: National Records of Scotland and mygov.scot, the official sources
# for the Scottish guide (checked on SCOTLAND_GUIDE_CHECKED_ON).
NRS_REGISTERING_URL = (
    "https://www.nrscotland.gov.uk/registration/registering-a-marriage-or-civil-partnership/"
)
NRS_SENDING_DOCUMENTS_URL = NRS_REGISTERING_URL + "?section=sending-your-documents"
NRS_FEES_DOCUMENTS_URL = NRS_REGISTERING_URL + "?section=fees-forms-and-documents-youll-need"
NRS_NON_UK_URL = NRS_REGISTERING_URL + "?section=if-you-re-a-non-uk-national"
NRS_ARRANGEMENTS_URL = "https://www.nrscotland.gov.uk/registration/making-arrangements-for-a-marriage-or-civil-partnership/"
MYGOV_GETTING_MARRIED_URL = "https://www.mygov.scot/getting-married"
SCOTLAND_GUIDE_CHECKED_ON = "24 December 2026"

# nidirect (the Northern Ireland government's site) pages for the Northern
# Ireland guide (checked on NI_GUIDE_CHECKED_ON).
NIDIRECT_CIVIL_CEREMONY_URL = "https://www.nidirect.gov.uk/articles/getting-married-civil-ceremony"
NIDIRECT_GIVE_NOTICE_URL = "https://www.nidirect.gov.uk/articles/how-and-when-give-notice-marriage"
NIDIRECT_MARRIAGE_GUIDANCE_URL = (
    "https://www.nidirect.gov.uk/articles/guidance-marriage-procedures-northern-ireland"
)
NIDIRECT_CIVIL_PARTNERSHIP_URL = (
    "https://www.nidirect.gov.uk/articles/registering-civil-partnership"
)
NIDIRECT_IMMIGRATION_URL = (
    "https://www.nidirect.gov.uk/articles/marriagecivil-partnership-and-immigration-control"
)
NIDIRECT_RELIGIOUS_URL = (
    "https://www.nidirect.gov.uk/articles/getting-married-religiousbelief-ceremony"
)
NI_GUIDE_CHECKED_ON = "24 December 2026"

#: Shown on every published page; ``{councils}`` names the page's region.
SITE_DISCLAIMER_TEMPLATE = (
    "This is an independent comparison of information published by {councils} "
    "councils. Always confirm details with the council before booking. "
    "Nothing here is legal advice."
)
SITE_DISCLAIMER = SITE_DISCLAIMER_TEMPLATE.format(councils="London")
