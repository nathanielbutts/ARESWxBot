"""Offline county overlays for regional WGS84 alert polygons."""
from dataclasses import dataclass
import json
from math import cos, radians
from pathlib import Path
import re

from .nws import polygon

ASSETS = Path(__file__).with_name("dashboard_assets")
BOUNDARY_DATA = ASSETS / "warren-county.geojson"
MAX_BOUNDARY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Boundary:
    name: str
    polygons: list


def parts(geometry):
    if geometry is None:
        return []
    return [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]


def load_boundaries(path, counties):
    with path.open("rb") as stream:
        data = stream.read(MAX_BOUNDARY_BYTES + 1)
    if len(data) > MAX_BOUNDARY_BYTES:
        raise ValueError("County boundary file exceeds 8 MiB.")
    collection = json.loads(data)
    if (not isinstance(collection, dict) or collection.get("type") != "FeatureCollection"
            or not isinstance(collection.get("features"), list)):
        raise ValueError("County boundaries must be a GeoJSON FeatureCollection.")
    result = {}
    for feature in collection["features"]:
        if not isinstance(feature, dict) or not isinstance(feature.get("properties"), dict):
            raise ValueError("Each boundary requires GeoJSON properties.")
        properties = feature["properties"]
        county = properties.get("GEOID")
        if not isinstance(county, str) or re.fullmatch(r"[0-9]{5}", county) is None:
            raise ValueError("Each boundary needs a five-digit GEOID string.")
        if county not in counties:
            continue
        name = properties.get("NAME")
        geometry = polygon(feature.get("geometry"))
        if not isinstance(name, str) or not name.strip() or geometry is None or county in result:
            raise ValueError("Each county requires one named Polygon or MultiPolygon boundary.")
        result[county] = Boundary(name, parts(geometry))
    return result


def bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def boxes_overlap(left, right):
    return (left[0] <= right[2] and right[0] <= left[2]
            and left[1] <= right[3] and right[1] <= left[3])


def cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def on_segment(a, b, p):
    return abs(cross(a, b, p)) <= 1e-12 and boxes_overlap(bounds((a, b)), (*p, *p))


def segments_overlap(a, b, c, d):
    if not boxes_overlap(bounds((a, b)), bounds((c, d))):
        return False
    ab_c, ab_d = cross(a, b, c), cross(a, b, d)
    cd_a, cd_b = cross(c, d, a), cross(c, d, b)
    return ((ab_c * ab_d < 0 and cd_a * cd_b < 0)
            or on_segment(a, b, c) or on_segment(a, b, d)
            or on_segment(c, d, a) or on_segment(c, d, b))


def in_ring(point, ring):
    inside = False
    x, y = point
    for a, b in zip(ring, ring[1:]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def in_polygon(point, rings):
    return in_ring(point, rings[0]) and not any(in_ring(point, hole) for hole in rings[1:])


def polygons_overlap(left, right):
    if not boxes_overlap(bounds(left[0]), bounds(right[0])):
        return False
    if in_polygon(left[0][0], right) or in_polygon(right[0][0], left):
        return True
    for left_ring in left:
        for right_ring in right:
            if not boxes_overlap(bounds(left_ring), bounds(right_ring)):
                continue
            if any(segments_overlap(a, b, c, d)
                   for a, b in zip(left_ring, left_ring[1:])
                   for c, d in zip(right_ring, right_ring[1:])):
                return True
    return False


def matching_counties(geometry, boundaries):
    polygons = parts(geometry)
    return {county for county, boundary in boundaries.items()
            if any(polygons_overlap(left, right) for left in polygons for right in boundary.polygons)}


def map_paths(boundaries, alert_geometries):
    county_parts = [shape for boundary in boundaries for shape in boundary.polygons]
    geometries = [parts(geometry) for geometry in alert_geometries if geometry is not None]
    frame = county_parts or [shape for geometry in geometries for shape in geometry]
    if not frame:
        return None
    west, south, east, north = bounds([point for shape in frame for point in shape[0]])
    factor = max(0.01, cos(radians((north + south) / 2)))
    width, height = (east - west) * factor, north - south
    scale = min(520 / max(width, 0.001), 310 / max(height, 0.001))
    origin_x, origin_y = (600 - width * scale) / 2, (360 - height * scale) / 2

    def paths(shapes):
        rings = [ring for shape in shapes for ring in shape]
        return " ".join(
            "M " + " L ".join(f"{origin_x + (x - west) * factor * scale:.2f},"
                               f"{origin_y + (north - y) * scale:.2f}" for x, y in ring) + " Z"
            for ring in rings
        )

    return [paths(boundary.polygons) for boundary in boundaries], [paths(geometry) for geometry in geometries]
