"""Draw bundled Census reference features in the radar image's WGS84 extent."""
from functools import lru_cache
from html import escape
import json

from .geometry import ASSETS, boxes_overlap
from .products import IMAGE_SIZE


@lru_cache(maxsize=1)
def basemap():
    return json.loads((ASSETS / "radar-basemap.json").read_text(encoding="utf-8"))


def radar_layers(bbox, boundaries, alerts):
    west, south, east, north = bbox
    width, height = IMAGE_SIZE

    def xy(point):
        lon, lat = point
        return ((lon - west) / (east - west) * width, (north - lat) / (north - south) * height)

    def path(lines, closed=False):
        end = " Z" if closed else ""
        return " ".join("M " + " L ".join(f"{x:.2f},{y:.2f}" for x, y in map(xy, line)) + end
                        for line in lines)

    data = basemap()
    background = []
    labels = []
    taken = []
    if boxes_overlap(bbox, data["extent"]):
        for name in ("water", "rivers", "roads", "interstates"):
            shapes = data[name]
            lines = [ring for polygon in shapes for ring in polygon] if name == "water" else shapes
            background.append(f'<path class="base-{name}" d="{path(lines, name == "water")}"/>')
        for name, lon, lat in data["towns"]:
            x, y = xy((lon, lat))
            label = (x - 4, y - 15, x + 10 + 9 * len(name), y + 6)
            if (label[0] < 3 or label[1] < 3 or label[2] > width - 3 or label[3] > height - 3
                    or any(boxes_overlap(label, prior) for prior in taken)):
                continue
            taken.append(label)
            place = " place-primary" if name == "Bowling Green" else ""
            labels.append(f'<circle class="place-dot" cx="{x:.2f}" cy="{y:.2f}" r="2.6"/>'
                          f'<text class="base-place{place}" x="{x + 6:.2f}" y="{y - 2:.2f}">'
                          f'{escape(name)}</text>')
    county_paths = "".join(
        f'<path class="radar-county" d="{path((ring for shape in item.polygons for ring in shape), True)}"/>'
        for item in boundaries
    )
    alert_paths = "".join(f'<path class="radar-alert" d="{path((ring for shape in polygons for ring in shape), True)}"/>'
                          for polygons in alerts if polygons)
    viewbox = f'aria-hidden="true" viewBox="0 0 {width} {height}"'
    base = f'<svg class="radar-base" {viewbox}>{"".join(background)}</svg>'
    over = f'<svg class="radar-top" {viewbox}>{county_paths}{alert_paths}{"".join(labels)}</svg>'
    return base, over, bool(background)
