"""Fetch timestamped, read-only products from NOAA and USGS."""
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
import json
from math import isfinite
import struct
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .geometry import in_polygon, on_segment, parts
from .nws import polygon, utc

RADAR = ("https://mapservices.weather.noaa.gov/eventdriven/rest/services/"
         "radar/radar_base_reflectivity_time/ImageServer")
SPC = "https://www.spc.noaa.gov/products/outlook/day1otlk_cat.nolyr.geojson"
STATIONS = "https://api.weather.gov/stations"
METAR = "https://aviationweather.gov/api/data/metar"
WATER = "https://api.waterdata.usgs.gov/ogcapi/v0/collections/latest-continuous/items"
IMAGE_SIZE = (640, 440)
MAX_BYTES = 4 * 1024 * 1024
CATEGORIES = ("TSTM", "MRGL", "SLGT", "ENH", "MDT", "HIGH")
OBS_METRICS = (
    ("temperature", "Temperature", "°F", {"degC": (1.8, 32), "degF": (1, 0)}),
    ("dewpoint", "Dew point", "°F", {"degC": (1.8, 32), "degF": (1, 0)}),
    ("relativeHumidity", "Relative humidity", "%", {"percent": (1, 0)}),
    ("windSpeed", "Wind speed", "mph", {"km_h-1": (0.621371, 0), "m_s-1": (2.236936, 0)}),
    ("windGust", "Wind gust", "mph", {"km_h-1": (0.621371, 0), "m_s-1": (2.236936, 0)}),
    ("barometricPressure", "Station pressure", "hPa", {"Pa": (0.01, 0), "hPa": (1, 0)}),
)
WATER_METRICS = {"00065": ("Gage height", "ft", {"ft"}),
                 "00060": ("Discharge", "ft³/s", {"ft^3/s", "ft3/s", "cfs"})}
REJECTED_QC = {"B", "Q", "X"}
TRUSTED_HOSTS = frozenset(urlsplit(url).netloc for url in (RADAR, SPC, STATIONS, METAR, WATER))


@dataclass(frozen=True)
class Sample:
    observed_at: str
    payload: dict
    image: bytes | None = None


class ProductError(Exception):
    def __init__(self, message, retry_after=None, status=None, *, connection_failed=False):
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status
        self.connection_failed = connection_failed


def provider_url(url):
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc not in TRUSTED_HOSTS or target.fragment:
        raise ProductError("Provider returned an unexpected URL.")
    return url


class ProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, provider_url(newurl))


def feature_properties(feature):
    if not isinstance(feature, dict) or feature.get("type") != "Feature" or not isinstance(feature.get("properties"), dict):
        raise ProductError("Provider returned an invalid GeoJSON feature.")
    return feature["properties"]


def feature_list(document):
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection" or not isinstance(document.get("features"), list):
        raise ProductError("Provider returned an invalid GeoJSON collection.")
    return document["features"]


def number(value):
    try:
        result = float(value) if type(value) in (int, float, str) else None
    except (ValueError, OverflowError):
        return None
    return result if result is not None and isfinite(result) else None


def metrics_for_station(properties):
    rows = []
    for key, label, unit, conversions in OBS_METRICS:
        raw = properties.get(key)
        if not isinstance(raw, dict):
            raw = {}
        quality = raw.get("qualityControl")
        if not isinstance(quality, str):
            quality = None
        value = number(raw.get("value"))
        code = raw.get("unitCode")
        code = code.removeprefix("wmoUnit:") if isinstance(code, str) else None
        converted = None
        if value is not None and code in conversions and quality not in REJECTED_QC:
            scale, offset = conversions[code]
            converted = number(value * scale + offset)
        rows.append({"label": label, "value": converted, "unit": unit, "quality": quality})
    return rows


def spc_stamp(properties, field):
    value = properties.get(field + "_ISO")
    if value is not None:
        return utc(value)
    value = properties.get(field)
    if not isinstance(value, str) or len(value) != 12 or not value.isascii() or not value.isdigit():
        raise ProductError("The SPC outlook is missing its UTC timestamps.")
    return utc(datetime.strptime(value, "%Y%m%d%H%M").replace(tzinfo=timezone.utc).isoformat())


def covers(point, shape):
    return in_polygon(point, shape) or any(
        on_segment(a, b, point) for ring in shape for a, b in zip(ring, ring[1:])
    )


class ProductClient:
    def __init__(self, user_agent, opener=None):
        self.user_agent = user_agent
        self.opener = opener if opener is not None else build_opener(ProviderRedirect())

    def read(self, url, accept):
        request = Request(provider_url(url), headers={"User-Agent": self.user_agent, "Accept": accept})
        deadline = monotonic() + 12
        data = bytearray()
        try:
            with self.opener.open(request, timeout=8) as response:
                while chunk := response.read1(min(65536, MAX_BYTES + 1 - len(data))):
                    data.extend(chunk)
                    if len(data) > MAX_BYTES or monotonic() >= deadline:
                        raise ProductError("Provider response exceeded its size or time budget.")
        except HTTPError as error:
            with error:
                delay = error.headers.get("Retry-After") if error.headers else None
                raise ProductError(f"Provider returned HTTP {error.code}.", delay, error.code) from None
        except (OSError, URLError, HTTPException) as error:
            raise ProductError(f"Provider connection failed ({type(error).__name__}).", connection_failed=True) from None
        if not data or len(data) > MAX_BYTES:
            raise ProductError("Provider returned an empty or oversized response.")
        return bytes(data)

    def document(self, url):
        try:
            return json.loads(self.read(url, "application/geo+json, application/json"))
        except (ValueError, UnicodeError, RecursionError):
            raise ProductError("Provider returned invalid JSON.") from None

    def radar(self, bbox):
        extent = ",".join(map(str, bbox))
        query = {
            "f": "json", "where": "category=1", "geometry": extent,
            "geometryType": "esriGeometryEnvelope", "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects", "orderByFields": "idp_validtime DESC,objectid DESC",
            "outFields": "idp_validtime,objectid", "returnGeometry": "false", "resultRecordCount": 1,
        }
        result = self.document(f"{RADAR}/query?{urlencode(query)}")
        try:
            attributes = result["features"][0]["attributes"]
            raster, milliseconds = attributes["objectid"], attributes["idp_validtime"]
            if type(raster) is not int or raster <= 0 or type(milliseconds) is not int or milliseconds <= 0:
                raise ValueError
            observed = utc(datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat())
        except (ValueError, KeyError, TypeError, IndexError, OverflowError, OSError):
            raise ProductError("NOAA returned no timestamped radar frame for this extent.") from None
        export = {"f": "image", "bbox": extent, "bboxSR": 4326, "imageSR": 4326,
                  "size": ",".join(map(str, IMAGE_SIZE)), "adjustAspectRatio": "false",
                  "format": "png32", "transparent": "true", "time": milliseconds,
                  "mosaicRule": json.dumps({"mosaicMethod": "esriMosaicLockRaster", "lockRasterIds": [raster]})}
        image = self.read(f"{RADAR}/exportImage?{urlencode(export)}", "image/png")
        if (len(image) < 33 or image[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or struct.unpack("!II", image[16:24]) != IMAGE_SIZE
                or image[-12:] != b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
            raise ProductError("NOAA returned an invalid radar image.")
        return Sample(observed, {"bbox": list(bbox), "raster_id": raster}, image)

    def observations(self, station):
        try:
            doc = self.document(f"{STATIONS}/{station}/observations/latest")
        except ProductError as error:
            if error.status not in (403, 404) and not error.connection_failed:
                raise
            return self.metar(station)
        properties = feature_properties(doc)
        provider_station = properties.get("station")
        if provider_station != f"{STATIONS}/{station}":
            raise ProductError("NWS observation does not match the configured station.")
        return Sample(utc(properties.get("timestamp")), {"station": station, "provider": "NWS station feed",
                                                         "metrics": metrics_for_station(properties)})

    def metar(self, station):
        query = urlencode({"ids": station, "format": "json"})
        reports = self.document(f"{METAR}?{query}")
        if not isinstance(reports, list):
            raise ProductError("Aviation Weather Center returned an invalid METAR response.")
        valid = [row for row in reports if isinstance(row, dict) and row.get("icaoId") == station
                 and type(row.get("obsTime")) is int and row["obsTime"] > 0]
        if not valid:
            raise ProductError("Aviation Weather Center supplied no dated METAR for this station.")
        report = max(valid, key=lambda row: row["obsTime"])
        timestamp = utc(datetime.fromtimestamp(report["obsTime"], timezone.utc).isoformat())
        conversions = (("temp", "Temperature", "°F", 1.8, 32),
                       ("dewp", "Dew point", "°F", 1.8, 32),
                       ("wspd", "Wind speed", "mph", 1.150779, 0),
                       ("wgst", "Wind gust", "mph", 1.150779, 0))
        metrics = []
        for key, label, unit, scale, offset in conversions:
            value = number(report.get(key))
            converted = number(value * scale + offset) if value is not None else None
            metrics.append({"label": label, "value": converted, "unit": unit, "quality": None})
        return Sample(timestamp, {"station": station, "provider": "NOAA Aviation Weather Center METAR",
                                  "metrics": metrics})

    def spc(self, point):
        features = feature_list(self.document(SPC))
        if not features:
            raise ProductError("The SPC feed supplied no dated Day 1 outlook.")
        windows = set()
        categories = []
        for feature in features:
            properties = feature_properties(feature)
            windows.add(tuple(spc_stamp(properties, key) for key in ("ISSUE", "VALID", "EXPIRE")))
            label = properties.get("LABEL")
            if label not in CATEGORIES:
                raise ProductError("SPC returned an unrecognized outlook category.")
            shape = polygon(feature.get("geometry"))
            if shape is None:
                raise ProductError("SPC returned a category without polygon geometry.")
            if any(covers(point, part) for part in parts(shape)):
                categories.append(label)
        if len(windows) != 1:
            raise ProductError("SPC outlook categories have inconsistent timestamps.")
        issued, begins, ends = windows.pop()
        if not begins < ends or issued >= ends:
            raise ProductError("SPC outlook timestamps are out of order.")
        risk = max(categories, key=CATEGORIES.index) if categories else None
        return Sample(issued, {"point": list(point), "category": risk, "valid_from": begins, "valid_until": ends})

    def water(self, gauge):
        query = {"monitoring_location_id": gauge, "parameter_code": "00065,00060",
                 "statistic_id": "00011", "limit": 100, "f": "json"}
        result = self.document(f"{WATER}?{urlencode(query)}")
        latest = {}
        for feature in feature_list(result):
            props = feature_properties(feature)
            code = props.get("parameter_code")
            if props.get("monitoring_location_id") != gauge or code not in WATER_METRICS:
                continue
            timestamp = utc(props.get("time"))
            if code not in latest or latest[code][0] < timestamp:
                latest[code] = timestamp, props
        if not latest:
            raise ProductError("USGS supplied no dated stage or discharge reading.")
        rows = []
        for code, (label, unit, accepted) in WATER_METRICS.items():
            timestamp, props = latest.get(code, (None, {}))
            value = number(props.get("value")) if props.get("unit_of_measure") in accepted else None
            rows.append({"label": label, "value": value, "unit": unit, "observed_at": timestamp,
                         "quality": props.get("approval_status"), "qualifier": props.get("qualifier")})
        return Sample(max(timestamp for timestamp, _ in latest.values()),
                      {"gauge": gauge, "metrics": rows})
