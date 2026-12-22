"""Verify offline recovery, cursor handoff and presentation isolation on restore."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from ares_wxbot.collector import database
from ares_wxbot.config import load_settings
from ares_wxbot.live import NWSClient, poll_cycle
from ares_wxbot.nws import utc
from ares_wxbot.presentation import approval_ids, initialize, muted
from ares_wxbot.recovery import page_outbox
import test_live
import test_presentation

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "tests" / "fixtures" / "expiry-during-outage.json"


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.active = self.directory / "exercise.sqlite3"
        self.config = ROOT / "config.example.yaml"

    def invoke(self, path, *args, expected=0):
        command = [sys.executable, "-m", "ares_wxbot", "--config", str(self.config),
                   "--db", str(path), *map(str, args)]
        result = subprocess.run(command, cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()] if expected == 0 else result.stderr

    def fixture(self, name, entries):
        file = self.directory / name
        file.write_text(json.dumps(entries))
        return file

    def test_pages_resume_and_restore_rejects_divergent_cursor(self):
        timeline = json.loads(SCENARIO.read_text())
        initial = self.fixture("initial.json", timeline[:2])
        self.invoke(self.active, "replay", initial)
        snapshot_path = self.directory / "saved.sqlite3"
        saved = self.invoke(self.active, "backup", snapshot_path)[0]
        self.assertEqual(stat.S_IMODE(snapshot_path.stat().st_mode), 0o600)
        self.invoke(self.active, "replay", self.fixture("later.json", timeline[2:]))
        full = self.invoke(self.active, "events")
        collected, cursor, more = [], None, True
        while more:
            args = [] if cursor is None else ["--after", cursor]
            page = self.invoke(self.active, "backfill", "--limit", 2, *args)[0]
            collected.extend(page["events"])
            cursor, more = page["next_cursor"], page["has_more"]
        self.assertEqual(collected, full)
        self.assertEqual(self.invoke(self.active, "backfill", "--after", cursor)[0],
                         {"events": [], "next_cursor": cursor, "has_more": False})

        restored = self.directory / "restored.sqlite3"
        report = self.invoke(restored, "restore", snapshot_path)[0]
        self.assertEqual(report["next_cursor"], saved["next_cursor"])
        self.assertEqual(self.invoke(restored, "events"), full[:saved["events"]])
        self.assertIn("absent from this database",
                      self.invoke(restored, "backfill", "--after", cursor, expected=1))
        self.invoke(restored, "replay", self.fixture("restored-later.json", timeline[2:]))
        self.assertIn("absent from this database",
                      self.invoke(restored, "backfill", "--after", cursor, expected=1))

    def test_outbox_byte_limit_still_advances_past_large_record(self):
        self.invoke(self.active, "replay", SCENARIO)
        with database(self.active, load_settings(self.config), write=False) as db:
            with patch("ares_wxbot.recovery.PAGE_BYTES", 1):
                first = page_outbox(db, None, 100)
                second = page_outbox(db, first["next_cursor"], 100)
            self.assertEqual(len(first["events"]), 1)
            self.assertEqual(len(second["events"]), 1)
            self.assertTrue(first["has_more"])
            self.assertNotEqual(first["next_cursor"], second["next_cursor"])

    def test_expanded_live_profile_polls_both_county_and_forecast_zones(self):
        path = self.directory / "expanded.yaml"
        sample = self.config.read_text().replace('county_fips: ["21227"]', 'county_fips: ["21227", "21213"]')
        sample = sample.replace('"21227": ["KYC227", "KYZ071"]',
                                '"21227": ["KYC227", "KYZ071"]\n    "21213": ["KYC213", "KYZ072"]')
        sample = sample.replace('exercise_mode: true', 'exercise_mode: false')
        sample = sample.replace('live_fetch_enabled: false', 'live_fetch_enabled: true')
        path.write_text(sample.replace("REPLACE_WITH_OPERATOR_CONTACT", "(WxBot Test, ops@localhost.test)"))
        settings = load_settings(path)
        issue = test_live.feature("simpson", "2026-12-16T19:00:00Z")
        issue["properties"]["geocode"]["UGC"] = ["KYZ072"]
        batch = test_live.collection(issue)
        opener = test_live.FakeOpener(batch, batch)
        live_db = self.directory / "expanded.sqlite3"
        with database(live_db, settings, write=True):
            pass
        result, _ = poll_cycle(live_db, settings, NWSClient(settings.live, opener), lambda: test_live.NOW)
        expected = ["KYC213,KYC227,KYZ071,KYZ072"]
        self.assertTrue(all(parse_qs(urlsplit(request.full_url).query)["zone"] == expected
                            for request, _ in opener.requests))
        self.assertEqual(result["alerts"][0]["event"]["area"]["county_fips"], ["21213"])

    def test_backup_uses_committed_snapshot_and_does_not_overwrite(self):
        self.invoke(self.active, "replay", SCENARIO)
        expected = self.invoke(self.active, "events")
        saved = self.directory / "saved.sqlite3"
        with sqlite3.connect(self.active) as writer:
            writer.execute("PRAGMA journal_mode=WAL").fetchone()
            writer.execute("INSERT INTO outbox (event_id, envelope) VALUES (?, ?)", ("uncommitted", "{}"))
            self.invoke(self.active, "backup", saved)
            writer.rollback()
        self.assertEqual(self.invoke(saved, "events"), expected)
        original = saved.read_bytes()
        self.assertIn("Choose a new SQLite destination",
                      self.invoke(self.active, "backup", saved, expected=1))
        self.assertEqual(saved.read_bytes(), original)
        self.assertIn("Choose a new SQLite destination",
                      self.invoke(self.active, "restore", saved, expected=1))
        broken = self.directory / "broken.sqlite3"
        broken.write_text("invalid database")
        broken.chmod(0o600)
        final = self.directory / "failed.sqlite3"
        self.assertIn("file is not a database", self.invoke(final, "restore", broken, expected=1))
        self.assertFalse(final.exists())
        self.assertEqual(list(self.directory.glob(".wxbot-snapshot-*")), [])

    def test_restoring_live_data_mutes_speech_and_withdraws_approvals(self):
        live = test_presentation.PresentationTest()
        live.setUp()
        self.addCleanup(live.doCleanups)
        self.config = live.case.config
        key = live.key
        live.command("approve", key)
        live.command("unmute")
        with database(live.case.db, live.settings, write=True) as db:
            initialize(db)
            db.execute("INSERT INTO speech_claims VALUES (?, ?)", (key, utc(live.now.isoformat())))
        saved = self.directory / "live-saved.sqlite3"
        restored = self.directory / "live-restored.sqlite3"
        self.invoke(live.case.db, "backup", saved)
        self.invoke(restored, "restore", saved)
        self.assertEqual(self.invoke(restored, "events"), self.invoke(live.case.db, "events"))
        with database(restored, live.settings, write=False) as db:
            self.assertTrue(muted(db))
            self.assertEqual(approval_ids(db), set())
            self.assertEqual(db.execute("SELECT event_id FROM speech_claims").fetchone()[0], key)
        with database(live.case.db, live.settings, write=False) as db:
            self.assertFalse(muted(db))
            self.assertEqual(approval_ids(db), {key})
        self.config = ROOT / "config.example.yaml"
        self.assertIn("separate database", self.invoke(self.directory / "mixed.sqlite3",
                                                      "restore", saved, expected=1))

    def test_24h_logical_clock_after_outage_and_restart(self):
        timeline = json.loads(SCENARIO.read_text())
        self.invoke(self.active, "replay", self.fixture("first.json", timeline[:5]))
        self.assertEqual(self.invoke(self.active, "status")[0]["source"]["freshness"], "stale")
        result = self.invoke(self.active, "replay", self.fixture("restart.json", timeline[5:]))
        self.assertEqual(result[-1]["source"]["state"], "ok")
        last = datetime.fromisoformat(timeline[-1]["at"])
        ticks = [{"at": (last + timedelta(hours=hour)).isoformat(), "kind": "tick"} for hour in range(1, 24)]
        replay = deepcopy(timeline[0])
        replay["at"] = (last + timedelta(hours=24)).isoformat()
        ticks.append(replay)
        final = self.invoke(self.active, "replay", self.fixture("overnight.json", ticks))[-1]
        self.assertEqual(final["counts"]["duplicates"], 1)
        self.assertEqual(final["alerts"][0]["state"], "expired")
        self.assertEqual(sum(row["event_type"] == "weather.alert" for row in self.invoke(self.active, "events")), 1)


if __name__ == "__main__":
    unittest.main()
