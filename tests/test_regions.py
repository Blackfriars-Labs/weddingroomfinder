"""Tests for regions: what each covers, and the registry's per-region checks."""

from __future__ import annotations

from londonrooms.models import Authority
from londonrooms.regions import (
    DEFAULT_REGION_ID,
    LONDON,
    MIDLANDS,
    NORTH,
    NORTHERN_IRELAND,
    OTHER_AREA,
    REGIONS,
    SCOTLAND,
    SOUTH_EAST,
    SOUTH_WEST,
    region_of_authority,
    regions_with_files,
)
from londonrooms.registry import EXPECTED_AUTHORITY_IDS, Registry
from londonrooms.site import area_of


def _council(authority_id: str, region: str | None = None) -> Authority:
    data = {"id": authority_id, "name": authority_id.replace("-", " ").title()}
    if region is not None:
        data["region"] = region
    return Authority.model_validate(data)


def _london() -> list[Authority]:
    return [_council(authority_id) for authority_id in sorted(LONDON.authority_ids)]


def test_regions_do_not_share_councils() -> None:
    assert not LONDON.authority_ids & MIDLANDS.authority_ids
    assert not LONDON.authority_ids & NORTH.authority_ids
    assert not MIDLANDS.authority_ids & NORTH.authority_ids
    assert not LONDON.authority_ids & SOUTH_EAST.authority_ids
    assert not MIDLANDS.authority_ids & SOUTH_EAST.authority_ids
    assert not NORTH.authority_ids & SOUTH_EAST.authority_ids
    for other in (LONDON, MIDLANDS, NORTH, SOUTH_EAST):
        assert not other.authority_ids & SOUTH_WEST.authority_ids
    for other in (LONDON, MIDLANDS, NORTH, SOUTH_EAST, SOUTH_WEST):
        assert not other.authority_ids & SCOTLAND.authority_ids
    for other in (LONDON, MIDLANDS, NORTH, SOUTH_EAST, SOUTH_WEST, SCOTLAND):
        assert not other.authority_ids & NORTHERN_IRELAND.authority_ids
    assert set(REGIONS) == {
        "london",
        "midlands",
        "north",
        "south-east",
        "south-west",
        "scotland",
        "northern-ireland",
    }


def test_london_is_the_33_councils_and_the_default() -> None:
    assert DEFAULT_REGION_ID == "london"
    assert len(LONDON.authority_ids) == 33
    assert LONDON.authority_ids == EXPECTED_AUTHORITY_IDS
    assert _council("camden").region == "london"


def test_the_midlands_is_the_west_and_east_midlands_councils() -> None:
    west_midlands_county = {
        "birmingham", "coventry", "dudley", "sandwell", "solihull", "walsall", "wolverhampton",
    }  # fmt: skip
    assert west_midlands_county < MIDLANDS.authority_ids
    assert len(MIDLANDS.authority_ids) == 24
    assert {"nottingham", "leicester", "lincolnshire", "herefordshire"} < MIDLANDS.authority_ids
    assert region_of_authority("birmingham") is MIDLANDS
    assert region_of_authority("camden") is LONDON
    assert region_of_authority("not-a-council") is None


def test_the_north_is_the_north_west_north_east_and_yorkshire_councils() -> None:
    assert len(NORTH.authority_ids) == 51
    assert {"manchester", "liverpool", "leeds", "newcastle-upon-tyne", "cumberland"} < (
        NORTH.authority_ids
    )
    assert region_of_authority("sheffield") is NORTH
    assert NORTH.name == "the North of England"
    assert NORTH.spatial_name == "North of England, United Kingdom"


def test_the_south_east_is_the_south_east_and_east_of_england_councils() -> None:
    assert len(SOUTH_EAST.authority_ids) == 30
    assert {"kent", "surrey", "hampshire", "essex", "norfolk"} < SOUTH_EAST.authority_ids
    assert region_of_authority("brighton-and-hove") is SOUTH_EAST
    assert SOUTH_EAST.name == "the South East and East"


def test_the_south_west_is_the_south_west_councils_and_wales() -> None:
    assert len(SOUTH_WEST.authority_ids) == 37
    assert {"cornwall", "devon", "bristol", "cardiff", "gwynedd"} < SOUTH_WEST.authority_ids
    assert region_of_authority("isle-of-anglesey") is SOUTH_WEST
    assert SOUTH_WEST.name == "the South West and Wales"


def test_every_london_area_council_is_a_london_council() -> None:
    in_areas = [i for ids in LONDON.areas.values() for i in ids]
    assert len(in_areas) == len(set(in_areas))
    assert set(in_areas) == LONDON.authority_ids


def test_a_region_without_areas_groups_everything_under_other() -> None:
    assert MIDLANDS.area_of("birmingham") == OTHER_AREA
    assert area_of("birmingham") == OTHER_AREA
    assert area_of("westminster") == "Central"


def test_london_alone_is_complete_and_a_planned_region_is_not_checked() -> None:
    assert Registry(_london()).coverage_problems() == []


def test_a_started_region_must_list_all_its_councils() -> None:
    registry = Registry([*_london(), _council("birmingham", "midlands")])
    missing = ", ".join(sorted(MIDLANDS.authority_ids - {"birmingham"}))
    assert registry.coverage_problems() == [f"missing authorities: {missing}"]


def test_a_complete_second_region_passes() -> None:
    west = [_council(i, "midlands") for i in sorted(MIDLANDS.authority_ids)]
    assert Registry([*_london(), *west]).coverage_problems() == []


def test_a_council_filed_under_the_wrong_region_is_caught() -> None:
    registry = Registry([*_london(), _council("coventry")])
    assert registry.coverage_problems() == ["unexpected authority ids: coventry"]


def test_an_unknown_region_is_caught() -> None:
    registry = Registry([*_london(), _council("douglas", "isle-of-man")])
    assert registry.coverage_problems() == ["douglas: unknown region isle-of-man"]


def test_london_must_stay_complete_even_when_another_region_is_present() -> None:
    london = [a for a in _london() if a.id != "camden"]
    west = [_council(i, "midlands") for i in sorted(MIDLANDS.authority_ids)]
    assert Registry([*london, *west]).coverage_problems() == ["missing authorities: camden"]


# --------------------------------------------------------------------------- #
# Wording drawn from the region
# --------------------------------------------------------------------------- #


def test_region_wording() -> None:
    assert LONDON.area_label("Central") == "Central London"
    assert LONDON.areas_phrase() == "Central, East, North, South and West London"
    assert LONDON.spatial_name == "London, United Kingdom"
    assert MIDLANDS.name == "the Midlands"
    assert MIDLANDS.adjective == "Midlands"
    assert MIDLANDS.possessive == "the Midlands'"
    assert MIDLANDS.spatial_name == "Midlands, United Kingdom"
    assert MIDLANDS.areas_phrase() == ""


def test_london_guides_keep_their_addresses_and_titles() -> None:
    from londonrooms.guides import GUIDES, guides_for

    assert guides_for(LONDON) == GUIDES
    assert [g.slug for g in GUIDES] == [
        "cheapest-register-office-wedding-london",
        "saturday-register-office-wedding-london",
        "sunday-register-office-wedding-london",
        "register-office-wedding-larger-groups-london",
        "register-office-wedding-cost-london",
        "cheapest-register-office-wedding-by-area-london",
    ]
    assert GUIDES[0].title == "The lowest register office ceremony fees in London"


def test_west_midlands_guides_read_well_and_skip_the_area_guide() -> None:
    from londonrooms.guides import guides_for

    guides = guides_for(MIDLANDS)
    assert [g.kind for g in guides] == ["cheapest", "saturday", "sunday", "large", "cost"]
    assert guides[0].slug == "cheapest-register-office-wedding-midlands"
    assert guides[1].title == "Register office weddings on a Saturday in the Midlands"
    assert guides[3].title == "Midlands register office rooms for larger weddings"
    for guide in guides:
        assert "London" not in guide.title + guide.description
        assert "in Midlands" not in guide.title + guide.description


def test_answers_use_the_region() -> None:
    from londonrooms.answers import count_answer

    rows = [object()] * 3
    assert (
        count_answer(rows, "a Sunday fee") == "3 London register office rooms publish a Sunday fee."
    )  # type: ignore[arg-type]
    assert (
        count_answer(rows, "a Sunday fee", MIDLANDS)  # type: ignore[arg-type]
        == "3 Midlands register office rooms publish a Sunday fee."
    )


def test_regions_with_files_lists_each_region_once_in_order(tmp_path):
    for name in ("westminster", "camden", "birmingham", "not-a-council"):
        (tmp_path / f"{name}.json").write_text("{}")
    assert [region.id for region in regions_with_files(tmp_path)] == ["london", "midlands"]


def test_regions_with_files_is_empty_for_an_empty_folder(tmp_path):
    assert regions_with_files(tmp_path) == []


def test_scotland_is_its_32_council_areas() -> None:
    assert len(SCOTLAND.authority_ids) == 32
    assert {"edinburgh", "glasgow", "highland", "na-h-eileanan-siar"} < SCOTLAND.authority_ids
    assert region_of_authority("shetland-islands") is SCOTLAND
    assert SCOTLAND.name == "Scotland"


def test_northern_ireland_is_its_11_district_councils() -> None:
    assert len(NORTHERN_IRELAND.authority_ids) == 11
    assert {"belfast", "derry-and-strabane", "mid-ulster"} < NORTHERN_IRELAND.authority_ids
    assert region_of_authority("fermanagh-and-omagh") is NORTHERN_IRELAND
    assert NORTHERN_IRELAND.name == "Northern Ireland"
