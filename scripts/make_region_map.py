"""Make src/londonrooms/uk_regions.json, the outlines behind the site's UK
region map. Run by hand when the regions change; the site build only reads
the JSON it writes.

Inputs, downloaded from the ONS Open Geography Portal (Open Government
Licence v3.0; contains OS data © Crown copyright and database right 2025):

- every council's outline, LAD_MAY_2025_UK_BUC, as GeoJSON in British
  National Grid (outSR=27700);
- the council-to-region lookup WD25_LAD25_CTYUA25_RGN25_CTRY25_UK_LU
  (fields LAD25CD, RGN25NM, CTRY25NM; distinct values), as Esri JSON.

    python scripts/make_region_map.py lad.geojson lookup.json

Councils are merged into the site's 7 regions by dropping the borders they
share, then simplified (Douglas-Peucker) to a few hundred points each.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

Point = tuple[float, float]
Ring = list[Point]

#: The site's regions, in map order, from the ONS region (or country) name.
GROUPS: dict[str, tuple[str, str]] = {
    "London": ("london", "London"),
    "West Midlands": ("midlands", "the Midlands"),
    "East Midlands": ("midlands", "the Midlands"),
    "North West": ("north", "the North of England"),
    "North East": ("north", "the North of England"),
    "Yorkshire and The Humber": ("north", "the North of England"),
    "South East": ("south-east", "the South East and East"),
    "East of England": ("south-east", "the South East and East"),
    "South West": ("south-west", "the South West and Wales"),
    "Wales": ("south-west", "the South West and Wales"),
    "Scotland": ("scotland", "Scotland"),
    "Northern Ireland": ("northern-ireland", "Northern Ireland"),
}

#: The councils of the site's current "West Midlands" (the metropolitan county).
WEST_MIDLANDS_COUNTY = {
    "Birmingham",
    "Coventry",
    "Dudley",
    "Sandwell",
    "Solihull",
    "Walsall",
    "Wolverhampton",
}

TOLERANCE = 1800.0  # metres: about a pixel on a map 300 px tall
MIN_AREA = 40e6  # square metres: islands smaller than this are left out
SHETLAND = (1_110_000, (110_000, -140_000))  # rings north of this move by this
SCALE = 1 / 2000  # metres per SVG unit


def rings_of(geometry: dict) -> list[Ring]:
    polygons = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    return [
        [(round(x, 1), round(y, 1)) for x, y in ring] for polygon in polygons for ring in polygon
    ]


def merge(rings: list[Ring]) -> list[Ring]:
    """The outline of several touching shapes: every edge two of them share
    is dropped, and the edges left are joined back into rings."""
    count: dict[frozenset[Point], int] = defaultdict(int)
    for ring in rings:
        for a, b in zip(ring, ring[1:], strict=False):
            if a != b:
                count[frozenset((a, b))] += 1
    following: dict[Point, list[Point]] = defaultdict(list)
    for ring in rings:
        for a, b in zip(ring, ring[1:], strict=False):
            if a != b and count[frozenset((a, b))] == 1:
                following[a].append(b)
    out: list[Ring] = []
    while following:
        start = next(iter(following))
        ring = [start]
        point = start
        while following.get(point):
            nxt = following[point].pop()
            if not following[point]:
                del following[point]
            ring.append(nxt)
            point = nxt
            if point == start:
                break
        if len(ring) > 3:
            out.append(ring)
    return out


def area(ring: Ring) -> float:
    return (
        abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False))) / 2
    )


def simplify(ring: Ring, tolerance: float) -> Ring:
    def distance(p: Point, a: Point, b: Point) -> float:
        (x, y), (x1, y1), (x2, y2) = p, a, b
        dx, dy = x2 - x1, y2 - y1
        if dx == dy == 0:
            return ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
        return abs(dy * x - dx * y + x2 * y1 - y2 * x1) / (dx * dx + dy * dy) ** 0.5

    keep = [False] * len(ring)
    keep[0] = keep[-1] = True
    # Split the closed ring at its farthest point, so both halves have ends.
    far = max(range(len(ring)), key=lambda i: distance(ring[i], ring[0], ring[0]))
    keep[far] = True
    stack = [(0, far), (far, len(ring) - 1)]
    while stack:
        first, last = stack.pop()
        best, index = 0.0, -1
        for i in range(first + 1, last):
            d = distance(ring[i], ring[first], ring[last])
            if d > best:
                best, index = d, i
        if best > tolerance:
            keep[index] = True
            stack += [(first, index), (index, last)]
    return [p for p, k in zip(ring, keep, strict=True) if k]


def path(rings: list[Ring], top: float) -> str:
    parts = []
    for ring in rings:
        points = [(round(x * SCALE, 1), round((top - y) * SCALE, 1)) for x, y in ring[:-1]]
        parts.append("M" + "L".join(f"{x:g},{y:g}" for x, y in points) + "Z")
    return "".join(parts)


def main(lad_path: str, lookup_path: str) -> None:
    lookup = {
        f["attributes"]["LAD25CD"]: f["attributes"]["RGN25NM"] or f["attributes"]["CTRY25NM"]
        for f in json.loads(Path(lookup_path).read_text())["features"]
    }
    by_group: dict[str, list[Ring]] = defaultdict(list)
    county: list[Ring] = []
    names: dict[str, str] = {}
    for feature in json.loads(Path(lad_path).read_text())["features"]:
        props = feature["properties"]
        group_id, name = GROUPS[lookup[props["LAD25CD"]]]
        names[group_id] = name
        rings = rings_of(feature["geometry"])
        by_group[group_id] += rings
        if props["LAD25NM"] in WEST_MIDLANDS_COUNTY:
            county += rings

    def outline(rings: list[Ring]) -> list[Ring]:
        merged = [r for r in merge(rings) if area(r) >= MIN_AREA]
        moved = []
        for ring in merged:
            if min(y for _, y in ring) > SHETLAND[0]:
                dx, dy = SHETLAND[1]
                ring = [(x + dx, y + dy) for x, y in ring]
            moved.append(simplify(ring, TOLERANCE))
        return [r for r in moved if len(r) > 3]

    shapes = {group_id: outline(rings) for group_id, rings in by_group.items()}
    county_shape = outline(county)
    every = [p for rings in shapes.values() for ring in rings for p in ring]
    left, right = min(x for x, _ in every), max(x for x, _ in every)
    bottom, top = min(y for _, y in every), max(y for _, y in every)

    def shifted(rings: list[Ring]) -> list[Ring]:
        return [[(x - left, y) for x, y in ring] for ring in rings]

    payload = {
        "source": (
            "ONS Open Geography Portal, LAD_MAY_2025_UK_BUC and "
            "WD25_LAD25_CTYUA25_RGN25_CTRY25_UK_LU (Open Government Licence v3.0)"
        ),
        "view_box": (
            f"0 0 {round((right - left) * SCALE, 1):g} {round((top - bottom) * SCALE, 1):g}"
        ),
        "regions": [
            {"id": group_id, "name": names[group_id], "d": path(shifted(shapes[group_id]), top)}
            for group_id in (
                "scotland",
                "northern-ireland",
                "north",
                "midlands",
                "south-west",
                "south-east",
                "london",
            )
        ],
        "west_midlands_county": path(shifted(county_shape), top),
    }
    out = Path(__file__).resolve().parents[1] / "src" / "londonrooms" / "uk_regions.json"
    out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    sizes = {r["id"]: r["d"].count("L") + r["d"].count("M") for r in payload["regions"]}
    print(
        out,
        out.stat().st_size,
        "bytes",
        sizes,
        "county",
        payload["west_midlands_county"].count("L"),
    )


if __name__ == "__main__":
    main(*sys.argv[1:3])
