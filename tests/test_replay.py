"""Exercise the Phase 0 scenarios through the local CLI."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def scenario(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


class ReplayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.db = self.directory / "exercise" / "events.sqlite3"
        self.command = [sys.executable, "-m", "ares_wxbot", "--db", str(self.db)]
        self.env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

    def cli(self, *args, expected=0):
        result = subprocess.run([*self.command, *map(str, args)], cwd=ROOT, env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def replay(self, steps):
        path = self.directory / "steps.json"
        path.write_text(json.dumps(steps))
        return self.cli("replay", path)

    def test_issue_update_cancel_and_late_arrival(self):
        steps = scenario("cancel-and-late-update")
        first, second = self.replay(steps[:2])
        self.assertEqual(first["alerts"][0]["state"], "active")
        self.assertEqual(second["alerts"][0]["revision"], "EXERCISE-A2")
        before = self.cli("events")
        events = [event for event in before if event["event_type"] == "weather.alert"]
        self.assertEqual(events[1]["supersedes"], events[0]["event_id"])
        duplicate, cancel, late = self.replay(steps[2:])
        self.assertEqual(duplicate["counts"], {"inserted": 0, "duplicates": 1, "conflicts": 0})
        self.assertEqual(cancel["alerts"][0]["state"], "canceled")
        self.assertEqual(cancel["review"][0]["missing_references"], ["EXERCISE-A3"])
        self.assertEqual(late["alerts"], cancel["alerts"])
        self.assertEqual(late["review"], [])
        after = self.cli("events")
        self.assertEqual(after[:len(before)], before)
        alerts = [event for event in after if event["event_type"] == "weather.alert"]
        self.assertEqual(len(alerts), 4)
        self.assertEqual(len({event["event_id"] for event in alerts}), 4)
        self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)

    def test_expiry_outage_restart_and_recovery(self):
        steps = scenario("expiry-during-outage")
        issue, timeout, empty, expired, stale = self.replay(steps[:5])
        self.assertEqual(issue["source"]["state"], "ok")
        self.assertEqual(timeout["source"]["state"], "degraded")
        self.assertEqual(timeout["source"]["last_success_at"], issue["as_of"])
        self.assertEqual(empty["source"]["last_success_at"], empty["as_of"])
        self.assertEqual(empty["alerts"][0]["state"], "active")
        self.assertEqual(expired["alerts"][0]["state"], "expired")
        self.assertEqual(stale["source"]["freshness"], "stale")
        self.assertEqual(stale["source"]["age_seconds"], 300)
        self.assertEqual(self.cli("status")[0]["source"], stale["source"])
        replayed, recovered = self.replay(steps[5:])
        self.assertEqual(replayed["counts"]["duplicates"], 1)
        self.assertEqual(replayed["alerts"], expired["alerts"])
        self.assertEqual(recovered["source"]["state"], "ok")
        self.assertEqual(recovered["alerts"], expired["alerts"])
        self.assertEqual(sum(e["event_type"] == "weather.alert" for e in self.cli("events")), 1)

    def test_unknown_status_and_county_filtering(self):
        steps = scenario("exercise-and-unknown-status")
        outside = deepcopy(steps[0]["snapshot"]["features"][0])
        outside["properties"].update(id="EXERCISE-OUTSIDE", geocode={"SAME": ["021111"]})
        actual = deepcopy(steps[0]["snapshot"]["features"][0])
        actual["properties"].update(id="EXERCISE-ACTUAL", status="Actual")
        steps[0]["snapshot"]["features"].extend([outside, actual])
        _, last = self.replay(steps)
        self.assertEqual([alert["root"] for alert in last["alerts"]], ["EXERCISE-C1"])
        self.assertEqual({row["provider_id"] for row in last["review"]},
                         {"EXERCISE-C2", "EXERCISE-ACTUAL"})
        self.assertTrue(all("unknown_status" in row["reasons"] for row in last["review"]))
        events = self.cli("events")
        self.assertTrue(all(event["is_exercise"] and event["verification"] == "unverified"
                            and event["visibility"] == "internal" for event in events))
        matching = next(event for event in events if event["source"].get("origin_id") == "EXERCISE-C1")
        self.assertEqual(matching["area"]["county_fips"], ["21227"])

    def test_malformed_poll_and_provider_id_conflict_preserve_original(self):
        initial = scenario("cancel-and-late-update")[0]
        self.replay([initial])
        original = self.cli("events")[0]
        damaged = deepcopy(initial)
        damaged["at"] = "2026-12-16T19:01:00Z"
        damaged["snapshot"]["features"].append({"type": "Feature", "properties": {}})
        conflict = deepcopy(initial)
        conflict["at"] = "2026-12-16T19:02:00Z"
        conflict["snapshot"]["features"][0]["properties"]["description"] = "Changed body"
        malformed, conflicted = self.replay([damaged, conflict])
        for result in (malformed, conflicted):
            self.assertEqual(result["source"]["state"], "degraded")
            self.assertEqual(result["source"]["last_success_at"], original["recorded_at"])
        self.assertEqual(conflicted["counts"]["conflicts"], 1)
        self.assertEqual(self.cli("status")[0]["alerts"][0]["event"], original)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
