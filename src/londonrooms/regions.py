"""The regions the site covers: London and six more, together the whole UK.

Each authority in ``data/authorities.yaml`` belongs to one region (London when
it does not say). A region lists every council it must cover, so a council left
out of the registry fails loudly, and the areas its councils are grouped into
in the search.

A region with no authority in the registry yet is *planned*: it is known here
but nothing is checked or built for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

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

    #: The region before a noun: "London register office", "West Midlands councils".
    adjective: str = "London"
    #: The region owning something: "London's register offices".
    possessive: str = "London's"
    #: Words added after an area's name to say it in full ("Central" + " London").
    area_suffix: str = ""
    #: Which bank holidays the site's date tools use: "england-wales",
    #: "scotland" or "northern-ireland".
    holidays: str = "england-wales"

    def area_of(self, authority_id: str) -> str:
        for area, ids in self.areas.items():
            if authority_id in ids:
                return area
        return OTHER_AREA

    def area_label(self, area: str) -> str:
        """ "Central" -> "Central London"."""
        return f"{area}{self.area_suffix}"

    def areas_phrase(self) -> str:
        """ "Central, East, North, South and West London"."""
        names = list(self.areas)
        if len(names) < 2:
            return self.area_label(names[0]) if names else ""
        return f"{', '.join(names[:-1])} and {names[-1]}{self.area_suffix}"

    @property
    def spatial_name(self) -> str:
        """The region as schema.org's spatialCoverage names it."""
        place = "Scotland" if self.id == "scotland" else self.adjective
        return f"{place}, United Kingdom"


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
    adjective="London",
    possessive="London's",
    area_suffix=" London",
)  # fmt: skip

#: The West Midlands and East Midlands regions (ONS), as one site region.
MIDLANDS = Region(
    id="midlands",
    name="the Midlands",
    authority_ids=frozenset(
        {
            # West Midlands: the metropolitan county's seven boroughs...
            "birmingham",
            "coventry",
            "dudley",
            "sandwell",
            "solihull",
            "walsall",
            "wolverhampton",
            # ...and the councils around it.
            "herefordshire",
            "shropshire",
            "staffordshire",
            "stoke-on-trent",
            "telford-and-wrekin",
            "warwickshire",
            "worcestershire",
            # East Midlands.
            "derby",
            "derbyshire",
            "leicester",
            "leicestershire",
            "lincolnshire",
            "north-northamptonshire",
            "nottingham",
            "nottinghamshire",
            "rutland",
            "west-northamptonshire",
        }
    ),
    map_centre=(52.75, -1.55, 8),
    adjective="Midlands",
    possessive="the Midlands'",
)

#: The North West, North East and Yorkshire and the Humber regions (ONS), as one
#: site region. Cumbria's registration service is split between Cumberland and
#: Westmorland and Furness since the 2023 reorganisation.
NORTH = Region(
    id="north",
    name="the North of England",
    authority_ids=frozenset(
        {
            # North East.
            "county-durham",
            "darlington",
            "gateshead",
            "hartlepool",
            "middlesbrough",
            "newcastle-upon-tyne",
            "north-tyneside",
            "northumberland",
            "redcar-and-cleveland",
            "south-tyneside",
            "stockton-on-tees",
            "sunderland",
            # North West.
            "blackburn-with-darwen",
            "blackpool",
            "bolton",
            "bury",
            "cheshire-east",
            "cheshire-west-and-chester",
            "cumberland",
            "halton",
            "knowsley",
            "lancashire",
            "liverpool",
            "manchester",
            "oldham",
            "rochdale",
            "salford",
            "sefton",
            "st-helens",
            "stockport",
            "tameside",
            "trafford",
            "warrington",
            "westmorland-and-furness",
            "wigan",
            "wirral",
            # Yorkshire and the Humber.
            "barnsley",
            "bradford",
            "calderdale",
            "doncaster",
            "east-riding-of-yorkshire",
            "kingston-upon-hull",
            "kirklees",
            "leeds",
            "north-east-lincolnshire",
            "north-lincolnshire",
            "north-yorkshire",
            "rotherham",
            "sheffield",
            "wakefield",
            "york",
        }
    ),
    map_centre=(54.2, -1.9, 7),
    adjective="North of England",
    possessive="the North of England's",
)

#: The South East and East of England regions (ONS), as one site region. Each
#: entry is a registration authority: a county or unitary council.
SOUTH_EAST = Region(
    id="south-east",
    name="the South East and East",
    authority_ids=frozenset(
        {
            # South East.
            "bracknell-forest",
            "brighton-and-hove",
            "buckinghamshire",
            "east-sussex",
            "hampshire",
            "isle-of-wight",
            "kent",
            "medway",
            "milton-keynes",
            "oxfordshire",
            "portsmouth",
            "reading",
            "slough",
            "southampton",
            "surrey",
            "west-berkshire",
            "west-sussex",
            "windsor-and-maidenhead",
            "wokingham",
            # East of England.
            "bedford",
            "cambridgeshire",
            "central-bedfordshire",
            "essex",
            "hertfordshire",
            "luton",
            "norfolk",
            "peterborough",
            "southend-on-sea",
            "suffolk",
            "thurrock",
        }
    ),
    map_centre=(51.75, 0.0, 7),
    adjective="South East and East",
    possessive="the South East and East's",
)

#: The South West of England region (ONS) and Wales, as one site region. Each
#: entry is a registration authority: a county or unitary council in England,
#: a principal council in Wales.
SOUTH_WEST = Region(
    id="south-west",
    name="the South West and Wales",
    authority_ids=frozenset(
        {
            # South West.
            "bath-and-north-east-somerset",
            "bournemouth-christchurch-and-poole",
            "bristol",
            "cornwall",
            "devon",
            "dorset",
            "gloucestershire",
            "isles-of-scilly",
            "north-somerset",
            "plymouth",
            "somerset",
            "south-gloucestershire",
            "swindon",
            "torbay",
            "wiltshire",
            # Wales.
            "blaenau-gwent",
            "bridgend",
            "caerphilly",
            "cardiff",
            "carmarthenshire",
            "ceredigion",
            "conwy",
            "denbighshire",
            "flintshire",
            "gwynedd",
            "isle-of-anglesey",
            "merthyr-tydfil",
            "monmouthshire",
            "neath-port-talbot",
            "newport",
            "pembrokeshire",
            "powys",
            "rhondda-cynon-taf",
            "swansea",
            "torfaen",
            "vale-of-glamorgan",
            "wrexham",
        }
    ),
    map_centre=(51.9, -3.6, 7),
    adjective="South West and Wales",
    possessive="the South West and Wales's",
)

SCOTLAND = Region(
    id="scotland",
    name="Scotland",
    # Scotland's 32 council areas, each its own registration authority.
    # Scottish marriage law differs from England and Wales's (notice, fees,
    # who may solemnise), so this region needs its own guide text.
    authority_ids=frozenset(
        {
            "aberdeen",
            "aberdeenshire",
            "angus",
            "argyll-and-bute",
            "clackmannanshire",
            "dumfries-and-galloway",
            "dundee",
            "east-ayrshire",
            "east-dunbartonshire",
            "east-lothian",
            "east-renfrewshire",
            "edinburgh",
            "falkirk",
            "fife",
            "glasgow",
            "highland",
            "inverclyde",
            "midlothian",
            "moray",
            "na-h-eileanan-siar",
            "north-ayrshire",
            "north-lanarkshire",
            "orkney-islands",
            "perth-and-kinross",
            "renfrewshire",
            "scottish-borders",
            "shetland-islands",
            "south-ayrshire",
            "south-lanarkshire",
            "stirling",
            "west-dunbartonshire",
            "west-lothian",
        }
    ),
    map_centre=(57.0, -4.3, 6),
    adjective="Scottish",
    possessive="Scotland's",
    holidays="scotland",
)

NORTHERN_IRELAND = Region(
    id="northern-ireland",
    name="Northern Ireland",
    # Northern Ireland's 11 district councils (since 2015), each its own
    # registration authority. Its marriage law differs from Great Britain's,
    # so this region needs its own guide text.
    authority_ids=frozenset(
        {
            "antrim-and-newtownabbey",
            "ards-and-north-down",
            "armagh-banbridge-and-craigavon",
            "belfast",
            "causeway-coast-and-glens",
            "derry-and-strabane",
            "fermanagh-and-omagh",
            "lisburn-and-castlereagh",
            "mid-and-east-antrim",
            "mid-ulster",
            "newry-mourne-and-down",
        }
    ),
    map_centre=(54.6, -6.7, 8),
    adjective="Northern Ireland",
    possessive="Northern Ireland's",
    holidays="northern-ireland",
)

REGIONS: dict[str, Region] = {
    region.id: region
    for region in (
        LONDON,
        MIDLANDS,
        NORTH,
        SOUTH_EAST,
        SOUTH_WEST,
        SCOTLAND,
        NORTHERN_IRELAND,
    )
}

#: Regions the live site publishes beside London. A region is added here on
#: launch day; until then `londonrooms site build --region <id>` previews it.
LIVE_EXTRA_REGIONS: tuple[str, ...] = (
    "midlands",
    "north",
    "south-east",
    "south-west",
    "scotland",
    "northern-ireland",
)


def region_of_authority(authority_id: str) -> Region | None:
    """The region whose list names this authority, if any."""
    for region in REGIONS.values():
        if authority_id in region.authority_ids:
            return region
    return None


def regions_with_files(directory: Path) -> list[Region]:
    """The regions that have at least one ``<authority>.json`` file in ``directory``.

    Tools that work on every council (not just the one region the site builds)
    use this to visit each region in turn, in a stable order.
    """
    found = {
        region.id: region
        for path in directory.glob("*.json")
        if (region := region_of_authority(path.stem)) is not None
    }
    return [found[region_id] for region_id in sorted(found)]
