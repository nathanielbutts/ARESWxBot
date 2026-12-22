"""Exercise dashboard rendering, county selection and stale feed behavior."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

from ares_wxbot.collector import apply_step, database
from ares_wxbot.config import load_settings
from ares_wxbot.geometry import BOUNDARY_DATA, load_boundaries, matching_counties
from ares_wxbot.live import Poll
from ares_wxbot.nws import utc

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "dashboard-preview.json"
START = utc("2026-12-16T19:01:00Z")


class DashboardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.db = self.work / "wx.sqlite3"
        self.config = self.work / "config.yaml"
        self.config.write_text((ROOT / "config.example.yaml").read_text())
        self.preview = json.loads(FIXTURE.read_text())[0]["snapshot"]

    def run_dashboard(self):
        command = [sys.executable, "-m", "ares_wxbot", "--config", str(self.config),
                   "--db", str(self.db), "dashboard", "--port", "0"]
        process = subprocess.Popen(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
        self.addCleanup(self.close_dashboard, process)
        line = process.stdout.readline()
        if not line:
            self.fail(process.stderr.read())
        self.port = urlsplit(line.strip().split()[-1]).port

    @staticmethod
    def close_dashboard(process):
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=5)

    def get(self, path="/", *headers):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", path, headers=dict(headers))
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode()
        finally:
            connection.close()

    def test_exercise_dashboard_geometry_county_filter_and_private_routes(self):
        self.config.write_text(self.config.read_text().replace(
            'county_fips: ["21227"]', 'county_fips: ["21227", "21213"]'))
        other = deepcopy(self.preview["features"][1])
        other["properties"].update(id="SIMPSON", event="Simpson exercise advisory",
                                   geocode={"SAME": ["021213"]})
        other["properties"]["description"] = "EXERCISE ONLY. <script>Test marker</script>"
        self.preview["features"].append(other)
        settings = load_settings(self.config)
        with database(self.db, settings, write=True) as db:
            apply_step(db, settings, START, "poll", self.preview)
        before = self.db.read_bytes()
        self.run_dashboard()
        code, headers, result = self.get()
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("Exercise data", result)
        self.assertIn("Simpson exercise advisory", result)
        self.assertIn("&lt;script&gt;Test marker&lt;/script&gt;", result)
        self.assertNotIn("<script>Test marker", result)

        code, _, result = self.get("/?county=21227")
        self.assertEqual(code, 200)
        self.assertNotIn("Simpson exercise advisory", result)
        self.assertIn("Current products (2)", result)
        self.assertIn("Polygon intersects county", result)
        self.assertIn("Provider county codes · No polygon supplied", result)
        self.assertIn("1 current alert polygon", result)
        self.assertIn("aria-labelledby=\"map-title map-summary\"", result)
        self.assertIn('<time datetime="2026-12-16T19:00:00.000000Z">Dec 16, 2026 13:00 CST</time>', result)
        self.assertIn('value="21227" selected', result)
        _, _, simpson = self.get("/?county=21213")
        self.assertIn("Simpson exercise advisory", simpson)
        self.assertNotIn("Severe Thunderstorm Warning", simpson)
        self.assertEqual(self.get("/?county=00000")[0], 400)
        self.assertEqual(self.get("/", ("Host", "example.test"))[0], 400)
        self.assertEqual(self.get("/dashboard.css")[0], 200)
        self.assertEqual(self.get("/events")[0], 404)
        self.assertEqual(self.db.read_bytes(), before)

    def test_stale_cache_then_expiry(self):
        settings = load_settings(self.config)
        with database(self.db, settings, write=True) as db:
            apply_step(db, settings, START, "poll", self.preview)
            apply_step(db, settings, utc("2026-12-16T19:03:00Z"), "failure", "Exercise timeout")
        self.run_dashboard()
        self.assertIn("Degraded", self.get()[2])
        with database(self.db, settings, write=True) as db:
            apply_step(db, settings, utc("2026-12-16T19:06:00Z"), "tick")
        _, _, result = self.get()
        self.assertIn("Stale", result)
        self.assertIn("Current products (2)", result)
        self.assertIn("Exercise timeout", result)
        with database(self.db, settings, write=True) as db:
            apply_step(db, settings, utc("2026-12-16T19:30:00Z"), "tick")
        result = self.get()[2]
        self.assertIn("Stale", result)
        self.assertIn("Current products (0)", result)
        self.assertIn("Recent expired or canceled products", result)
        self.assertIn("Expired product", result)
        self.assertNotIn('class="alert-area"', result)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alerts WHERE state = 'expired'").fetchone()[0], 1)

    def test_polygon_only_issue_is_removed_after_referenced_cancellation(self):
        settings = load_settings(self.config)
        issue = self.preview["features"][0]
        cancellation = deepcopy(issue)
        cancellation.update(geometry=None)
        sent = utc("2026-12-16T19:05:00Z")
        cancellation["properties"].update(
            id="EXERCISE-CANCEL", messageType="Cancel", sent=sent, effective=sent,
            references=[{"identifier": issue["properties"]["id"]}],
        )
        with database(self.db, settings, write=True) as db:
            apply_step(db, settings, START, "poll", self.preview)
        self.run_dashboard()
        self.assertIn("Current products (2)", self.get("/?county=21227")[2])
        with database(self.db, settings, write=True) as db:
            snapshot = {"type": "FeatureCollection", "features": [cancellation]}
            apply_step(db, settings, sent, "poll", snapshot)
        result = self.get("/?county=21227")[2]
        self.assertIn("Current products (1)", result)
        self.assertIn("County from linked alert", result)
        self.assertIn("Canceled", result)
        self.assertNotIn('class="alert-area"', result)

    def test_live_view_uses_wall_clock_and_cached_product_display(self):
        options = self.config.read_text().replace("exercise_mode: true", "exercise_mode: false")
        options = options.replace("live_fetch_enabled: false", "live_fetch_enabled: true")
        self.config.write_text(options.replace("REPLACE_WITH_OPERATOR_CONTACT", "(WxBot Test, ops@localhost.test)"))
        settings = load_settings(self.config)
        now = datetime.now(timezone.utc)
        current = utc(now.isoformat())
        expires = utc((now + timedelta(minutes=20)).isoformat())
        feature = self.preview["features"][0]
        feature["properties"].update(status="Actual", messageType="Update",
                                     references=[{"identifier": "missing-parent"}],
                                     sent=current, effective=current, expires=expires)
        collection = {"type": "FeatureCollection", "features": [feature]}
        with database(self.db, settings, write=True) as db:
            data = Poll(collection, collection, current, False)
            apply_step(db, settings, current, "live_poll", data)
        self.run_dashboard()
        result = self.get()[2]
        self.assertIn('src="/dashboard.js"', result)
        self.assertIn("NWS active feed", result)
        self.assertIn("Earlier product unavailable", result)
        self.assertIn("Open NWS product", result)
        self.assertIn("Current products (1)", result)
        old = utc("2001-01-01T00:00:00Z")
        with database(self.db, settings, write=True) as db:
            db.execute("UPDATE feed SET succeeded = ?, clock = ?", (old, old))
            row = db.execute("SELECT id, envelope FROM revisions").fetchone()
            payload = json.loads(row["envelope"])
            payload["payload"]["expires_at"] = utc("2001-01-01T00:20:00Z")
            db.execute("UPDATE revisions SET envelope = ? WHERE id = ?", (json.dumps(payload), row["id"]))
        result = self.get()[2]
        self.assertIn("Stale", result)
        self.assertIn("Current products (0)", result)
        self.assertIn("Expired product", result)

    def test_map_crossing_containment_holes_and_disjoint_cases(self):
        boundaries = load_boundaries(BOUNDARY_DATA, ("21227",))
        self.assertEqual(matching_counties(self.preview["features"][0]["geometry"], boundaries), {"21227"})
        outside = {"type": "Polygon", "coordinates": [[[-87.2, 36.8], [-87.1, 36.8],
                                                       [-87.1, 36.9], [-87.2, 36.8]]]}
        self.assertEqual(matching_counties(outside, boundaries), set())
        exterior = [[-88, 36], [-85, 36], [-85, 38], [-88, 38], [-88, 36]]
        hole = [[-87, 36.5], [-86, 36.5], [-86, 37.5], [-87, 37.5], [-87, 36.5]]
        self.assertEqual(matching_counties({"type": "Polygon", "coordinates": [exterior]}, boundaries), {"21227"})
        self.assertEqual(matching_counties({"type": "Polygon", "coordinates": [exterior, hole]}, boundaries), set())
        self.assertEqual(matching_counties(None, boundaries), set())


if __name__ == "__main__":
    unittest.main()
