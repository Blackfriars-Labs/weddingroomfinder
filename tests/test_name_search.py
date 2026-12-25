"""The header's search by name: the list of names, and the matching in search.js."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_site import registry, verified_dir  # noqa: F401  (fixtures)

from londonrooms.registry import Registry
from londonrooms.site import SEARCH_INDEX, build_site

SEARCH_JS = Path(__file__).parents[1] / "src/londonrooms/templates/static/search.js"

INDEX = {
    "regions": [["london", "London", ""], ["north", "the North of England", "north/"]],
    "councils": [
        ["London Borough of Camden", "camden", 0, 1],
        ["St Helens Borough Council", "st-helens", 1, 1],
        ["Middlesbrough Council", "middlesbrough", 1, 1],
        ["Brighton & Hove City Council", "brighton-and-hove", 1, 1],
        ["City of London Corporation", "camden", 0, 0, "London Borough of Camden"],
    ],
    "rooms": [
        ["Council Chamber", "Camden Town Hall", 0, "camden-chamber"],
        ["Mayor's Parlour", "St Helens Town Hall", 1, "st-helens-parlour"],
        ["Oak Room", "Civic Centre", 2, "middlesbrough-oak"],
        ["Café Royal Suite", "Royal Oak House", 3, "brighton-cafe"],
    ],
}


def _find(*queries: str) -> list[dict[str, object] | None]:
    return _run(
        f"""{json.dumps(queries)}.map((query) => {{
  const found = find(names, query);
  return found && {{ councils: ids(found.councils), rooms: ids(found.rooms), close: found.close }};
}})"""
    )


def _run(expression: str) -> list[dict[str, object] | None]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs Node")
    script = f"""
globalThis.window = {{}};
globalThis.document = {{ getElementById: () => null }};
(0, eval)(require("fs").readFileSync({json.dumps(str(SEARCH_JS))}, "utf8"));
const {{ prepare, find, roomsFor }} = window.LondonRoomsSearch;
const names = prepare({json.dumps(INDEX)});
const ids = (list) => list.map((one) => one.id);
console.log(JSON.stringify({expression}));
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


@pytest.mark.parametrize(
    ("query", "councils", "rooms"),
    [
        ("camd", ["camden"], ["camden-chamber"]),
        ("saint helens", ["st-helens"], ["st-helens-parlour"]),
        ("mayors parlour", [], ["st-helens-parlour"]),
        ("cafe", [], ["brighton-cafe"]),
        ("brighton and hove", ["brighton-and-hove"], ["brighton-cafe"]),
        ("civic center", [], ["middlesbrough-oak"]),
        # The room's own name comes before a building of that name.
        ("oak", [], ["middlesbrough-oak", "brighton-cafe"]),
        # A council whose register office another one runs leads to that one.
        ("city of london", ["camden"], []),
        # What people call it, whatever the council calls it.
        ("registry office camden", ["camden"], ["camden-chamber"]),
    ],
)
def test_names_are_found_as_people_type_them(
    query: str, councils: list[str], rooms: list[str]
) -> None:
    assert _find(query) == [{"councils": councils, "rooms": rooms, "close": False}]


def test_a_slip_still_finds_the_place_and_says_it_is_not_exact() -> None:
    for found in _find("middlesborough", "camdne", "midlesbrough", "brighten"):
        assert found is not None
        assert found["close"]
        assert found["councils"]
    assert _find("xyzzy", "b", "  ", "<b>") == [
        {"councils": [], "rooms": [], "close": True},
        None,
        None,
        None,
    ]


def test_the_filter_keeps_this_regions_rooms_and_counts_the_others() -> None:
    kept = _run(
        """["oak", "camden", "city of london", "parlour", "xyzzy", "c"].map((text) => {
  const found = roomsFor(names, text, "london");
  return found && [Object.keys(found.ids), found.elsewhere.map((e) => [e.region.id, e.rooms])];
})"""
    )
    assert kept == [
        [[], [["north", 2]]],
        [["camden-chamber"], []],
        # No room of its own: those of the council that serves it.
        [["camden-chamber"], []],
        [[], [["north", 1]]],
        [[], []],
        None,  # one letter is too little to filter on
    ]


def test_every_page_has_the_search_and_every_name_leads_to_a_page(
    verified_dir: Path,  # noqa: F811
    registry: Registry,  # noqa: F811
    tmp_path: Path,
) -> None:
    out = tmp_path / "site"
    build_site(verified_dir, registry, out)
    pages = list(out.rglob("*.html"))
    assert pages
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert text.count('id="site-search"') == 1, page
        # Only pages that list rooms also have the name filter, under its own label.
        lists_rooms = 'id="day-select"' in text or 'id="map-date"' in text
        assert text.count(">Filter by council or room name</label>") == int(lists_rooms), page
        assert "static/search.js" in text
    index = json.loads((out / SEARCH_INDEX).read_text(encoding="utf-8"))
    assert len(index["rooms"]) == len(list((out / "rooms").iterdir()))
    for council in index["councils"]:
        assert (out / "authorities" / council[1] / "index.html").exists()
    for _, _, council_at, room_id in index["rooms"]:
        assert (out / "rooms" / room_id / "index.html").exists()
        assert council_at < len(index["councils"])
