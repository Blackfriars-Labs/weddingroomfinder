"""Tests for regions: what each covers, and the registry's per-region checks."""

from __future__ import annotations

from londonrooms.models import Authority
from londonrooms.regions import (
    DEFAULT_REGION_ID,
    LONDON,
    OTHER_AREA,
    REGIONS,
    WEST_MIDLANDS,
    region_of_authority,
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
    assert not LONDON.authority_ids & WEST_MIDLANDS.authority_ids
    assert set(REGIONS) == {"london", "west-midlands"}


def test_london_is_the_33_councils_and_the_default() -> None:
    assert DEFAULT_REGION_ID == "london"
    assert len(LONDON.authority_ids) == 33
    assert LONDON.authority_ids == EXPECTED_AUTHORITY_IDS
    assert _council("camden").region == "london"


def test_west_midlands_is_its_seven_boroughs() -> None:
    assert WEST_MIDLANDS.authority_ids == {
        "birmingham", "coventry", "dudley", "sandwell", "solihull", "walsall", "wolverhampton",
    }  # fmt: skip
    assert region_of_authority("birmingham") is WEST_MIDLANDS
    assert region_of_authority("camden") is LONDON
    assert region_of_authority("not-a-council") is None


def test_every_london_area_council_is_a_london_council() -> None:
    in_areas = [i for ids in LONDON.areas.values() for i in ids]
    assert len(in_areas) == len(set(in_areas))
    assert set(in_areas) == LONDON.authority_ids


def test_a_region_without_areas_groups_everything_under_other() -> None:
    assert WEST_MIDLANDS.area_of("birmingham") == OTHER_AREA
    assert area_of("birmingham") == OTHER_AREA
    assert area_of("westminster") == "Central"


def test_london_alone_is_complete_and_a_planned_region_is_not_checked() -> None:
    assert Registry(_london()).coverage_problems() == []


def test_a_started_region_must_list_all_its_councils() -> None:
    registry = Registry([*_london(), _council("birmingham", "west-midlands")])
    assert registry.coverage_problems() == [
        "missing authorities: coventry, dudley, sandwell, solihull, walsall, wolverhampton"
    ]


def test_a_complete_second_region_passes() -> None:
    west = [_council(i, "west-midlands") for i in sorted(WEST_MIDLANDS.authority_ids)]
    assert Registry([*_london(), *west]).coverage_problems() == []


def test_a_council_filed_under_the_wrong_region_is_caught() -> None:
    registry = Registry([*_london(), _council("coventry")])
    assert registry.coverage_problems() == ["unexpected authority ids: coventry"]


def test_an_unknown_region_is_caught() -> None:
    registry = Registry([*_london(), _council("glasgow", "scotland")])
    assert registry.coverage_problems() == ["glasgow: unknown region scotland"]


def test_london_must_stay_complete_even_when_another_region_is_present() -> None:
    london = [a for a in _london() if a.id != "camden"]
    west = [_council(i, "west-midlands") for i in sorted(WEST_MIDLANDS.authority_ids)]
    assert Registry([*london, *west]).coverage_problems() == ["missing authorities: camden"]
