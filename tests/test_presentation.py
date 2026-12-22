"""Exercise approval, loopback OBS, speech claims and the offline radar basemap."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from ares_wxbot.collector import apply_step, database, snapshot
from ares_wxbot.config import load_settings
from ares_wxbot.live import Poll
from ares_wxbot.nws import utc
from ares_wxbot.presentation import claim_speech, may_continue, speak_text
from ares_wxbot.radar_basemap import radar_layers
import test_dashboard

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = "Official <fixture> & text\nUse the next line."
EMPTY = {"type": "FeatureCollection", "features": []}


class PresentationTest(unittest.TestCase):
    def setUp(self):
        self.case = test_dashboard.DashboardTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        config = self.case.config.read_text()
        config = config.replace("exercise_mode: true", "exercise_mode: false")
        config = config.replace("live_fetch_enabled: false", "live_fetch_enabled: true")
        config = config.replace("tts_enabled: false", "tts_enabled: true")
        config = config.replace("public_output_enabled: false", "public_output_enabled: true")
        config = config.replace("REPLACE_WITH_OPERATOR_CONTACT", "(WxBot Test, ops@localhost.test)")
        self.case.config.write_text(config)
        self.settings = load_settings(self.case.config)
        self.now = datetime.now(timezone.utc)
        feature = self.case.preview["features"][1]
        issued = utc((self.now - timedelta(seconds=5)).isoformat())
        feature["properties"].update(status="Actual", sent=issued, effective=issued,
                                     expires=utc((self.now + timedelta(minutes=20)).isoformat()),
                                     description=MESSAGE)
        self.feed = {"type": "FeatureCollection", "features": [feature]}
        with database(self.case.db, self.settings, write=True) as db:
            now = utc(self.now.isoformat())
            apply_step(db, self.settings, now, "live_poll", Poll(self.feed, self.feed, now, False))
            self.event = snapshot(db, self.settings)["alerts"][0]["event"]
        self.key = self.event["event_id"]

    def command(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "ares_wxbot", "--config", str(self.case.config),
             "--db", str(self.case.db), "presentation", *args],
            cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            text=True, capture_output=True, timeout=6,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout) if code == 0 else result.stderr

    def test_local_obs_approval_revocation_stale_and_exact_wording(self):
        self.case.run_dashboard()
        _, _, content = self.case.get("/obs")
        self.assertIn("No approved current NWS alerts.", content)
        self.assertNotIn("Official", content)
        listing = self.command("list")
        self.assertTrue(listing["muted"])
        self.assertEqual(listing["eligible"][0]["official_text"], MESSAGE)
        self.assertTrue(self.command("approve", self.key)["approved"])
        code, headers, content = self.case.get("/obs")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("Official &lt;fixture&gt; &amp; text\nUse the next line.", content)
        self.assertNotIn(self.key, content)
        self.assertFalse(self.command("revoke", self.key)["approved"])
        self.assertNotIn("Official", self.case.get("/obs")[2])
        self.command("approve", self.key)
        with database(self.case.db, self.settings, write=True) as db:
            db.execute("UPDATE feed SET succeeded = ?",
                       (utc((self.now - timedelta(minutes=10)).isoformat()),))
        _, _, content = self.case.get("/obs")
        self.assertNotIn("Official", content)
        self.assertIn("Approved alert feed unavailable.", content)
        self.assertIn("eligible current", self.command("approve", self.key, code=1))

    def test_mute_release_and_persistent_speech_claim(self):
        self.command("approve", self.key)
        with database(self.case.db, self.settings, write=True) as db:
            state = snapshot(db, self.settings)
            self.assertIsNone(claim_speech(db, state))
        self.command("unmute")
        self.assertTrue(may_continue(self.case.db, self.settings, self.event))
        with database(self.case.db, self.settings, write=True) as db:
            self.assertEqual(claim_speech(db, snapshot(db, self.settings))["payload"]["official_text"], MESSAGE)
        with database(self.case.db, self.settings, write=True) as db:
            self.assertIsNone(claim_speech(db, snapshot(db, self.settings)))
        self.command("mute")
        self.assertFalse(may_continue(self.case.db, self.settings, self.event))
        self.assertTrue(self.command("list")["eligible"][0]["speech_claimed"])

    def test_speech_engine_receives_exact_utf8_and_stops_on_mute(self):
        engine = Mock()
        engine.__enter__ = Mock(return_value=engine)
        engine.__exit__ = Mock(return_value=False)
        engine.poll.return_value = None
        captured = []

        def open_player(argv, stdin):
            captured.append((argv, stdin.read()))
            return engine

        with patch("ares_wxbot.presentation.subprocess.Popen", side_effect=open_player):
            permission = Mock(side_effect=[True, False])
            result = speak_text("/path/espeak-ng", "NWS • line\nNext", permission)
        self.assertEqual(result, "interrupted")
        self.assertEqual(captured, [(["/path/espeak-ng", "-b", "1", "--stdin"], "NWS • line\nNext".encode())])
        engine.terminate.assert_called_once()

    def test_exercise_cannot_open_or_approve_obs(self):
        original = self.case.config.read_text()
        self.case.config.write_text(original.replace("exercise_mode: false", "exercise_mode: true")
                                    .replace("live_fetch_enabled: true", "live_fetch_enabled: false"))
        self.case.db = self.case.work / "exercise.sqlite3"
        settings = load_settings(self.case.config)
        with database(self.case.db, settings, write=True) as db:
            apply_step(db, settings, utc(self.now.isoformat()), "tick")
        self.case.run_dashboard()
        self.assertEqual(self.case.get("/obs")[0], 404)
        self.assertIn("requires a live profile", self.command("approve", self.key, code=1))

    def test_active_snapshot_can_remove_speech_and_obs_without_cancel(self):
        self.command("approve", self.key)
        self.command("unmute")
        self.assertTrue(may_continue(self.case.db, self.settings, self.event))
        with database(self.case.db, self.settings, write=True) as db:
            now = utc(datetime.now(timezone.utc).isoformat())
            apply_step(db, self.settings, now, "live_poll", Poll(EMPTY, EMPTY, now, False))
        self.assertFalse(may_continue(self.case.db, self.settings, self.event))
        self.assertEqual(self.command("list")["eligible"], [])


class RadarBasemapTest(unittest.TestCase):
    def test_warren_reference_layers_and_off_region(self):
        under, over, local = radar_layers((-87.4, 36.25, -85.45, 37.7), [], [])
        self.assertTrue(local)
        self.assertIn("base-interstates", under)
        self.assertIn("base-rivers", under)
        self.assertIn("Bowling Green", over)
        under, over, local = radar_layers((-123, 41, -121, 42), [], [])
        self.assertFalse(local)
        self.assertNotIn("base-interstates", under)
        self.assertNotIn("Bowling Green", over)
