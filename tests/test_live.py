"""Cover the live adapter with representative NWS-shaped responses and no network."""
from datetime import datetime
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from ares_wxbot.collector import database, snapshot
from ares_wxbot.config import LiveSettings, Settings, load_settings
from ares_wxbot.live import NWSClient, poll_cycle, retry_delay

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.fromisoformat("2026-12-16T19:01:00Z")


def feature(name, sent, action="Alert", *, predecessor=None, vtec=(), status="Actual"):
    identity = f"urn:oid:2.49.0.1.840.0.{name}"
    references = [] if predecessor is None else [{"identifier": predecessor}]
    return {
        "type": "Feature", "id": f"https://api.weather.gov/alerts/{identity}", "geometry": None,
        "properties": {
            "id": identity, "sent": sent, "effective": sent, "expires": "2026-12-16T19:10:00Z",
            "messageType": action, "status": status, "event": "Winter Weather Advisory",
            "description": "Model description.\nProvider wording.", "instruction": "Model instruction.",
            "references": references, "geocode": {"SAME": [], "UGC": ["KYZ071"]},
            "parameters": {"VTEC": list(vtec)},
        },
    }


def collection(*features, pagination=None):
    result = {"type": "FeatureCollection", "features": list(features)}
    if pagination is not None:
        result["pagination"] = pagination
    return result


class FakeOpener:
    def __init__(self, *pages):
        self.pages = iter(pages)
        self.requests = []

    def open(self, request, *, timeout):
        self.requests.append((request, timeout))
        page = next(self.pages)
        if isinstance(page, Exception):
            raise page
        data = json.dumps(page).encode() if isinstance(page, dict) else page
        return BytesIO(data)


class LiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "live.sqlite3"
        self.live = LiveSettings({"21227": ("KYC227", "KYZ071")}, "(WxBot Test, ops@localhost.test)", 60, 24)
        self.settings = Settings("test-live", "us-ky-warren", "Warren County, Kentucky",
                                 ("21227",), ZoneInfo("America/Chicago"), 300, self.path, self.live)
        with database(self.path, self.settings, write=True):
            pass
        self.issue = feature("issue", "2026-12-16T13:00:00-06:00")

    def cycle(self, at, *responses):
        opener = FakeOpener(*responses)
        client = NWSClient(self.live, opener)
        result, delay = poll_cycle(self.path, self.settings, client, lambda: datetime.fromisoformat(at))
        return result, delay, opener.requests

    def test_active_and_history_requests_and_mode_isolation(self):
        exercise_feature = feature("test", "2026-12-16T19:00:00Z", status="Test")
        second_page = {"next": "https://api.weather.gov/alerts?cursor=second"}
        result, _, requests = self.cycle(
            NOW.isoformat(), collection(pagination=second_page),
            collection(self.issue, exercise_feature), collection(self.issue),
        )
        self.assertFalse(result["exercise"])
        self.assertEqual(result["source"]["state"], "ok")
        self.assertEqual(result["counts"]["inserted"], 1)
        self.assertEqual(len(result["nws_active_feed"]["products"]), 1)
        event = result["alerts"][0]["event"]
        self.assertEqual(event["area"]["county_fips"], ["21227"])
        self.assertEqual(event["verification"], "official_source")
        self.assertEqual(event["payload"]["official_text"], "Model description.\nProvider wording.\n\nModel instruction.")
        self.assertEqual(event["occurred_at"], "2026-12-16T19:00:00.000000Z")
        expected = [{"zone": ["KYC227,KYZ071"], "status": ["actual"], "limit": ["100"],
                     "start": ["2026-12-15T19:01:00.000000Z"], "end": ["2026-12-16T19:01:00.000000Z"]},
                    {"cursor": ["second"]},
                    {"zone": ["KYC227,KYZ071"], "status": ["actual"], "limit": ["100"], "active": ["true"]}]
        self.assertEqual([parse_qs(urlsplit(req.full_url).query) for req, _ in requests], expected)
        self.assertEqual({req.get_header("User-agent") for req, _ in requests}, {self.live.user_agent})
        self.assertEqual({req.get_header("Accept") for req, _ in requests}, {"application/geo+json"})
        self.assertTrue(all(0 < timeout <= 10 for _, timeout in requests))
        exercise = Settings("test-live", "us-ky-warren", "Warren County, Kentucky",
                            ("21227",), self.settings.zone, 300, self.path)
        with self.assertRaisesRegex(ValueError, "separate database"):
            with database(self.path, exercise, write=False):
                pass

    def test_outage_partial_polls_and_history_cancellation_survive_restart(self):
        before, _, _ = self.cycle(NOW.isoformat(), collection(self.issue), collection(self.issue))
        headers = Message()
        headers["Retry-After"] = "360"
        failed, delay, _ = self.cycle("2026-12-16T19:06:00Z", collection(),
                                       HTTPError("https://api.weather.gov/alerts", 429, "", headers, BytesIO()))
        self.assertEqual(delay, 360)
        self.assertEqual(failed["source"]["last_success_at"], before["source"]["last_success_at"])
        self.assertEqual(failed["source"]["freshness"], "stale")
        self.assertEqual(failed["alerts"][0]["state"], "active")
        self.assertEqual(failed["nws_active_feed"], before["nws_active_feed"])
        cancel = feature("cancel", "2026-12-16T19:05:00Z", "Update",
                         predecessor=self.issue["properties"]["id"],
                         vtec=("/O.CAN.KLMK.WW.Y.0001.000000T0000Z-261216T1910Z/",))
        after, _, requests = self.cycle("2026-12-16T19:07:00Z", collection(cancel), collection())
        self.assertEqual(after["source"]["state"], "ok")
        self.assertEqual(after["alerts"][0]["state"], "canceled")
        self.assertEqual(after["alerts"][0]["event"]["supersedes"], before["alerts"][0]["event"]["event_id"])
        history = parse_qs(urlsplit(requests[0][0].full_url).query)
        self.assertEqual(history["start"], ["2026-12-16T18:51:00.000000Z"])
        self.assertEqual(after["nws_active_feed"]["products"], [])

    def test_bad_responses_and_elapsed_expiry(self):
        before, _, _ = self.cycle(NOW.isoformat(), collection(self.issue), collection(self.issue))
        for bad, detail in [(b"{broken", "invalid JSON"), (URLError(TimeoutError()), "request failed"),
                            (collection(pagination={"next": "https://example.org/alerts"}), "unexpected alert URL")]:
            failed, _, requests = self.cycle("2026-12-16T19:03:00Z", bad)
            self.assertIn(detail, failed["source"]["last_failure"])
            self.assertEqual(len(requests), 1)
            self.assertEqual(failed["nws_active_feed"], before["nws_active_feed"])
        with database(self.path, self.settings, write=False) as db:
            status = snapshot(db, self.settings, wall_time="2026-12-16T19:11:00.000000Z")
        self.assertEqual(status["source"]["freshness"], "stale")
        self.assertEqual(status["alerts"][0]["state"], "expired")
        self.assertFalse(status["nws_active_feed"]["products"][0]["product_unexpired"])
        headers = Message()
        failure, _, _ = self.cycle(
            "2026-12-16T19:11:00Z",
            HTTPError("https://api.weather.gov/alerts", 503, "", headers, BytesIO()),
        )
        self.assertIn("503", failure["source"]["last_failure"])
        self.assertEqual(failure["alerts"][0]["state"], "expired")

    def test_mixed_cancel_and_gap(self):
        self.cycle(NOW.isoformat(), collection(self.issue), collection(self.issue))
        update = feature("mixed", "2026-12-16T19:02:00Z", "Update",
                         predecessor=self.issue["properties"]["id"],
                         vtec=("/O.CAN.KLMK.WW.Y.0001.000000T0000Z-261216T1910Z/",
                               "/O.CON.KLMK.WW.Y.0002.000000T0000Z-261216T1910Z/"))
        result, _, _ = self.cycle("2026-12-16T19:03:00Z", collection(update), collection(self.issue))
        self.assertEqual(result["alerts"][0]["state"], "active")
        self.assertIn("ambiguous_cancel", result["review"][0]["reasons"])
        result, _, _ = self.cycle("2026-12-18T19:00:00Z", collection(), collection())
        self.assertTrue(result["nws_active_feed"]["history_gap"])
        result, _, _ = self.cycle("2026-12-18T19:01:00Z", collection(), collection())
        self.assertTrue(result["nws_active_feed"]["history_gap"])
        self.assertEqual(result["alerts"][0]["state"], "expired")

    def test_default_config_and_live_contact_gate(self):
        path = ROOT / "config.example.yaml"
        self.assertIsNone(load_settings(path).live)
        live_yaml = path.read_text().replace("exercise_mode: true", "exercise_mode: false")
        live_yaml = live_yaml.replace("live_fetch_enabled: false", "live_fetch_enabled: true")
        config = self.path.parent / "config.yaml"
        config.write_text(live_yaml)
        with self.assertRaisesRegex(ValueError, "contact_user_agent"):
            load_settings(config)
        config.write_text(live_yaml.replace("REPLACE_WITH_OPERATOR_CONTACT", self.live.user_agent))
        settings = load_settings(config)
        self.assertEqual(settings.database, Path("data/live/events.sqlite3"))
        self.assertEqual(settings.live.zones, self.live.zones)
        self.assertEqual(retry_delay("Wed, 16 Dec 2026 19:02:00 GMT", NOW), 60)
