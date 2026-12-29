"""Generate the bundled Europe base map from Natural Earth (public domain).

Usage:
    python scripts/build_map_asset.py /path/to/ne_110m_admin_0_countries.geojson

The output has no labels or data points. Live vehicle hotspots are drawn at
runtime by ``armp_bot.cards``; this script only prepares the static basemap.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

WIDTH, HEIGHT, SCALE = 936, 520, 2
WEST, EAST, SOUTH, NORTH = -25.0, 45.0, 34.0, 72.0

WATER_TOP = (12, 21, 34)
WATER_BOTTOM = (14, 26, 42)
LAND = (25, 29, 38)
BORDER = (57, 65, 79)
GRID = (24, 39, 57)


def _pixel(lon: float, lat: float) -> tuple[float, float]:
    x = (lon - WEST) / (EAST - WEST) * WIDTH * SCALE
    y = (NORTH - lat) / (NORTH - SOUTH) * HEIGHT * SCALE
    return x, y


def _iter_polygons(geometry: dict[str, Any]):
    if geometry["type"] == "Polygon":
        yield geometry["coordinates"]
    elif geometry["type"] == "MultiPolygon":
        yield from geometry["coordinates"]


def build(source: Path, output: Path) -> None:
    data = json.loads(source.read_text(encoding="utf-8"))
    width, height = WIDTH * SCALE, HEIGHT * SCALE
    image = Image.new("RGB", (width, height), WATER_TOP)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        mix = y / max(1, height - 1)
        color = tuple(round(a + (b - a) * mix) for a, b in zip(WATER_TOP, WATER_BOTTOM, strict=True))
        draw.line((0, y, width, y), fill=color)

    for lon in range(-20, 41, 10):
        x = round(_pixel(lon, SOUTH)[0])
        draw.line((x, 0, x, height), fill=GRID, width=SCALE)
    for lat in range(40, 71, 10):
        y = round(_pixel(WEST, lat)[1])
        draw.line((0, y, width, y), fill=GRID, width=SCALE)

    rings: list[list[tuple[float, float]]] = []
    for feature in data["features"]:
        geometry = feature.get("geometry") or {}
        if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            continue
        for polygon in _iter_polygons(geometry):
            for ring in polygon:
                lons = [point[0] for point in ring]
                lats = [point[1] for point in ring]
                if max(lons) < WEST or min(lons) > EAST or max(lats) < SOUTH or min(lats) > NORTH:
                    continue
                rings.append([_pixel(lon, lat) for lon, lat, *_ in ring])

    for ring in rings:
        if len(ring) >= 3:
            draw.polygon(ring, fill=LAND)
    for ring in rings:
        if len(ring) >= 2:
            draw.line(ring, fill=BORDER, width=SCALE, joint="curve")

    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=36 * SCALE, fill=255)
    final = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    final.paste(
        image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS),
        (0, 0),
        mask.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    final.save(output, "PNG", optimize=True)
    print(f"Wrote {output} ({output.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Natural Earth admin-0 countries GeoJSON")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "armp_bot" / "assets" / "europe-map.png",
    )
    args = parser.parse_args()
    build(args.source, args.output)


if __name__ == "__main__":
    main()
