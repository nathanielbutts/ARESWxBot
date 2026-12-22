"""Fixture coverage for the supplemental adapters, cache and offline dashboard."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import re
import struct
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from zlib import compress, crc32

from ares_wxbot.collector import database
from ares_wxbot.config import load_settings
from ares_wxbot.nws import utc
from ares_wxbot.product_cache import collect_product, radar_image, view
from ares_wxbot.products import IMAGE_SIZE, ProductClient, ProductError
import test_dashboard

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-12-16T19:20:00Z")


def png(rgb=(20, 100, 160)):
    width, height = IMAGE_SIZE

    def chunk(kind, data):
        return (struct.pack("!I", len(data)) + kind + data
                + struct.pack("!I", crc32(kind + data)))
    header = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + bytes(rgb) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", compress(pixels)) + chunk(b"IEND", b""))


class Responses:
    def __init__(self, *responses):
        self.requests = []
        self.responses = iter(responses)

    def open(self, request, *, timeout):
        self.requests.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return BytesIO(response if isinstance(response, bytes) else json.dumps(response).encode())


def published(at):
    return {"features": [{"attributes": {"objectid": 17, "idp_validtime": int(at.timestamp() * 1000)}}]}


def weather_feature(properties, geometry=None):
    return {"type": "Feature", "properties": properties, "geometry": geometry}


def gauge_row(code, value, unit, at=NOW, quality="Provisional"):
    return weather_feature({"monitoring_location_id": "USGS-03314500", "parameter_code": code,
                            "time": at.isoformat(), "value": value, "unit_of_measure": unit,
                            "approval_status": quality})


def station_report(at):
    return weather_feature({
        "station": "https://api.weather.gov/stations/KBWG", "timestamp": at.isoformat(),
        "temperature": {"value": 20, "unitCode": "wmoUnit:degC", "qualityControl": "V"},
        "dewpoint": {"value": 10, "unitCode": "wmoUnit:degC", "qualityControl": "Q"},
        "windSpeed": {"value": 16.09344, "unitCode": "wmoUnit:km_h-1", "qualityControl": "S"},
        "windGust": {"value": None, "unitCode": "wmoUnit:km_h-1"},
        "barometricPressure": {"value": 101325, "unitCode": "wmoUnit:Pa", "qualityControl": "C"},
    })


def outlook(now):
    window = {"ISSUE_ISO": (now - timedelta(hours=1)).isoformat(), "VALID_ISO": now.isoformat(),
              "EXPIRE_ISO": (now + timedelta(hours=10)).isoformat()}
    shape = [[[-88, 35], [-85, 35], [-85, 38], [-88, 38], [-88, 35]]]
    return {"type": "FeatureCollection", "features": [
        weather_feature({**window, "LABEL": label}, {"type": "Polygon", "coordinates": shape})
        for label in ("MRGL", "ENH")
    ]}


def config_for_products(text):
    text = text.replace("exercise_mode: true", "exercise_mode: false")
    text = text.replace("live_fetch_enabled: false", "live_fetch_enabled: true")
    text = text.replace("REPLACE_WITH_OPERATOR_CONTACT", "(WxBot Test, ops@localhost.test)")
    for product in ("radar", "observations", "spc", "water"):
        text = text.replace(f"{product}_enabled: false", f"{product}_enabled: true")
    return text


class ProductTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "products.sqlite3"
        config = self.directory / "live.yaml"
        config.write_text(config_for_products((ROOT / "config.example.yaml").read_text()))
        self.settings = load_settings(config)
        self.products = self.settings.live.products
        self.agent = self.settings.live.user_agent
        with database(self.path, self.settings, write=True):
            pass

    def state(self, settings=None, at=NOW):
        settings = settings or self.settings
        with database(self.path, settings, write=False) as db:
            return view(db, settings, utc(at.isoformat()))

    def collect(self, name, *responses, clock=NOW):
        client = ProductClient(self.agent, Responses(*responses))
        return collect_product(self.path, self.settings, client, name, self.products.sources()[name], lambda: clock)

    def test_legacy_warren_profile_can_enable_radar_with_existing_switch(self):
        profile = self.directory / "legacy.yaml"
        text = (ROOT / "config.example.yaml").read_text()
        text = config_for_products(text)
        new_keys = ("radar_bbox:", "observation_station:", "spc_point:", "water_gauge:")
        profile.write_text("\n".join(line for line in text.splitlines()
                                     if not line.lstrip().startswith(new_keys)))
        self.assertEqual(load_settings(profile).live.products.sources(), self.products.sources())
        profile.write_text(profile.read_text().replace("exercise_mode: false", "exercise_mode: true")
                           .replace("live_fetch_enabled: true", "live_fetch_enabled: false"))
        self.assertIsNone(load_settings(profile).live)

    def test_radar_uses_same_timestamp_and_raster_for_image(self):
        responses = Responses(published(NOW), png())
        sample = ProductClient(self.agent, responses).radar(self.products.radar_bbox)
        self.assertEqual(sample.observed_at, utc(NOW.isoformat()))
        query, export = [parse_qs(urlsplit(request.full_url).query) for request in responses.requests]
        self.assertEqual(query["orderByFields"], ["idp_validtime DESC,objectid DESC"])
        self.assertEqual(query["geometry"], export["bbox"])
        self.assertEqual(export["time"], [str(int(NOW.timestamp() * 1000))])
        self.assertEqual(json.loads(export["mosaicRule"][0])["lockRasterIds"], [17])
        with self.assertRaisesRegex(ProductError, "invalid radar image"):
            ProductClient(self.agent, Responses(published(NOW), b"wrong image")).radar(self.products.radar_bbox)

    def test_observation_conversions_unknown_and_metar_fallback(self):
        station = self.products.station
        sample = ProductClient(self.agent, Responses(station_report(NOW))).observations(station)
        rows = {item["label"]: item for item in sample.payload["metrics"]}
        self.assertAlmostEqual(rows["Temperature"]["value"], 68)
        self.assertAlmostEqual(rows["Wind speed"]["value"], 10, places=4)
        self.assertEqual(rows["Dew point"]["quality"], "Q")
        self.assertIsNone(rows["Dew point"]["value"])
        self.assertIsNone(rows["Wind gust"]["value"])
        self.assertAlmostEqual(rows["Station pressure"]["value"], 1013.25)
        error = HTTPError("https://api.weather.gov", 403, "", Message(), BytesIO())
        metar = [{"icaoId": "KBWG", "obsTime": int(NOW.timestamp()), "temp": 20, "wspd": 10,
                  "wgst": None, "altim": 1013}]
        sample = ProductClient(self.agent, Responses(error, metar)).observations(station)
        self.assertEqual(sample.payload["provider"], "NOAA Aviation Weather Center METAR")
        metrics = {item["label"]: item for item in sample.payload["metrics"]}
        self.assertAlmostEqual(metrics["Wind speed"]["value"], 11.50779)
        self.assertIsNone(metrics["Temperature"]["quality"])
        self.assertNotIn("Station pressure", metrics)

    def test_outlook_category_validity_and_gauge_quality(self):
        data = outlook(NOW)
        sample = ProductClient(self.agent, Responses(data)).spc(self.products.spc_point)
        self.assertEqual(sample.payload["category"], "ENH")
        outside = ProductClient(self.agent, Responses(data)).spc((-90, 37))
        self.assertIsNone(outside.payload["category"])
        empty = {"type": "FeatureCollection", "features": []}
        with self.assertRaisesRegex(ProductError, "no dated"):
            ProductClient(self.agent, Responses(empty)).spc(self.products.spc_point)
        self.collect("spc", data)
        self.assertEqual(self.state(at=NOW - timedelta(minutes=1))["spc"]["state"], "upcoming")
        self.assertEqual(self.state(at=NOW + timedelta(hours=10))["spc"]["state"], "stale")
        self.collect("water", {"type": "FeatureCollection", "features": [
            gauge_row("00065", "9.4", "ft", quality="Provisional"), gauge_row("00060", None, "ft^3/s"),
        ]})
        gauge = self.state()["water"]
        stage, discharge = gauge["payload"]["metrics"]
        self.assertEqual((stage["value"], stage["quality"]), (9.4, "Provisional"))
        self.assertIsNone(discharge["value"])

    def test_failure_retry_and_older_response_preserve_cached_bytes(self):
        self.assertEqual(self.state()["radar"]["state"], "unavailable")
        frame = png()
        self.collect("radar", published(NOW), frame)
        radar = self.state()["radar"]
        self.assertEqual(radar["state"], "current")
        key = radar["image_key"]
        headers = Message()
        headers["Retry-After"] = "900"
        retry = self.collect("radar", HTTPError("https://mapservices.weather.noaa.gov", 429, "", headers, BytesIO()),
                             clock=NOW + timedelta(minutes=5))
        self.assertEqual(retry, "900")
        self.assertEqual(self.state(at=NOW + timedelta(minutes=5))["radar"]["state"], "degraded")
        self.assertEqual(self.state(at=NOW + timedelta(minutes=15))["radar"]["state"], "stale")
        self.collect("radar", published(NOW - timedelta(minutes=1)), png((6, 40, 100)),
                     clock=NOW + timedelta(minutes=16))
        radar = self.state(at=NOW + timedelta(minutes=16))["radar"]
        self.assertIn("older sample", radar["problem"])
        self.assertEqual(radar["image_key"], key)
        with database(self.path, self.settings, write=False) as db:
            self.assertEqual(radar_image(db, self.settings, key), frame)

    def test_dashboard_serves_scoped_cached_products_offline(self):
        case = test_dashboard.DashboardTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.config.write_text(config_for_products(case.config.read_text()))
        case.db = self.path
        moment = datetime.now(timezone.utc)
        old = moment - timedelta(minutes=20)
        self.collect("radar", published(old), png(), clock=moment)
        self.collect("observations", station_report(moment), clock=moment)
        self.collect("spc", outlook(moment), clock=moment)
        self.collect("water", {"type": "FeatureCollection", "features": [
            gauge_row("00065", "9.4", "ft", moment)]}, clock=moment)
        case.run_dashboard()
        code, headers, body = case.get()
        self.assertEqual(code, 200)
        self.assertIn("Regional radar</h2><span>Stale", body)
        self.assertIn("Station observations", body)
        self.assertIn("68.0 °F", body)
        self.assertIn("Enhanced risk", body)
        self.assertIn("9.4 ft", body)
        self.assertIn("Provisional", body)
        self.assertIn("img-src 'self'", headers["Content-Security-Policy"])
        key = re.search(r'/radar.png\?frame=([a-f0-9]{64})', body)[1]
        connection = HTTPConnection("127.0.0.1", case.port, timeout=5)
        try:
            connection.request("GET", f"/radar.png?frame={key}")
            response = connection.getresponse()
            self.assertEqual(response.getheader("Content-Type"), "image/png")
            self.assertEqual(response.read(), png())
        finally:
            connection.close()
        self.assertEqual(case.get("/radar.png?frame=" + "0" * 64)[0], 404)


if __name__ == "__main__":
    unittest.main()
