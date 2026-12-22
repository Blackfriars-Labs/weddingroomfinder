"""The regions the site covers: London, and the West Midlands to come.

Each authority in ``data/authorities.yaml`` belongs to one region (London when
it does not say). A region lists every council it must cover, so a council left
out of the registry fails loudly, and the areas its councils are grouped into
in the search.

A region with no authority in the registry yet is *planned*: it is known here
but nothing is checked or built for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_REGION_ID = "london"

#: Where a council goes when its region draws no areas, or it is in none of them.
OTHER_AREA = "Other"


@dataclass(frozen=True)
class Region:
    id: str
    #: The region's name as a reader says it: "London", "the West Midlands".
    name: str
    #: Every local authority the region must cover, by registry id.
    authority_ids: frozenset[str]
    #: Areas used to group councils in the search, in display order.
    areas: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Where the map opens: latitude, longitude, zoom.
    map_centre: tuple[float, float, int] = (51.5072, -0.1276, 10)

    def area_of(self, authority_id: str) -> str:
        for area, ids in self.areas.items():
            if authority_id in ids:
                return area
        return OTHER_AREA


LONDON = Region(
    id="london",
    name="London",
    # London's 33 local authorities: the 32 boroughs plus the City of London.
    authority_ids=frozenset(
        {
            "barking-and-dagenham", "barnet", "bexley", "brent", "bromley",
            "camden", "city-of-london", "croydon", "ealing", "enfield",
            "greenwich", "hackney", "hammersmith-and-fulham", "haringey",
            "harrow", "havering", "hillingdon", "hounslow", "islington",
            "kensington-and-chelsea", "kingston-upon-thames", "lambeth",
            "lewisham", "merton", "newham", "redbridge", "richmond-upon-thames",
            "southwark", "sutton", "tower-hamlets", "waltham-forest",
            "wandsworth", "westminster",
        }
    ),
    # Parts of London, as the London Plan's five sub-regions draw them.
    areas={
        "Central": (
            "camden", "city-of-london", "islington", "kensington-and-chelsea",
            "lambeth", "southwark", "westminster",
        ),
        "East": (
            "barking-and-dagenham", "bexley", "greenwich", "hackney", "havering",
            "lewisham", "newham", "redbridge", "tower-hamlets", "waltham-forest",
        ),
        "North": ("barnet", "enfield", "haringey"),
        "South": (
            "bromley", "croydon", "kingston-upon-thames", "merton",
            "richmond-upon-thames", "sutton", "wandsworth",
        ),
        "West": (
            "brent", "ealing", "hammersmith-and-fulham", "harrow", "hillingdon", "hounslow",
        ),
    },
    map_centre=(51.5072, -0.1276, 10),
)  # fmt: skip

WEST_MIDLANDS = Region(
    id="west-midlands",
    name="the West Midlands",
    # The seven metropolitan boroughs of the West Midlands county.
    authority_ids=frozenset(
        {"birmingham", "coventry", "dudley", "sandwell", "solihull", "walsall", "wolverhampton"}
    ),
    map_centre=(52.4862, -1.8904, 10),
)

REGIONS: dict[str, Region] = {region.id: region for region in (LONDON, WEST_MIDLANDS)}


def region_of_authority(authority_id: str) -> Region | None:
    """The region whose list names this authority, if any."""
    for region in REGIONS.values():
        if authority_id in region.authority_ids:
            return region
    return None
