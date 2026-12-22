"""Operator approval and local, revision-deduplicated speech."""
from datetime import datetime, timezone
from getpass import getuser
import shutil
import subprocess
from tempfile import TemporaryFile
from time import monotonic, sleep
from uuid import UUID

from .collector import database, snapshot
from .nws import utc
from .live import polling_lock

TABLES = (
    """CREATE TABLE IF NOT EXISTS presentation_approvals (
        event_id TEXT PRIMARY KEY, approved INTEGER NOT NULL, changed_at TEXT NOT NULL, operator TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS speech_control (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1), muted INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS speech_claims (
        event_id TEXT PRIMARY KEY, claimed_at TEXT NOT NULL
    )""",
)


def timestamp():
    return utc(datetime.now(timezone.utc).isoformat())


def available(db):
    return db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='presentation_approvals'"
    ).fetchone() is not None


def candidates(state):
    if state["exercise"] or state["source"]["state"] != "ok":
        return {}
    active = {item["event"]["event_id"] for item in state["nws_active_feed"]["products"]
              if item["product_unexpired"] is True and item["county_scope"] == "matched"}
    return {event["event_id"]: event for item in state["alerts"] if item["state"] == "active"
            and (event := item["event"])["event_id"] in active
            and event["event_type"] == "weather.alert"
            and event["source"]["origin"] == "nws-api" and event["verification"] == "official_source"
            and event["is_exercise"] is False and event["payload"]["status"] == "actual"
            and event["payload"]["action"] in ("issue", "update")}


def approval_ids(db):
    if not available(db):
        return set()
    return {row["event_id"] for row in db.execute("SELECT event_id FROM presentation_approvals WHERE approved=1")}


def approved_events(db, state):
    approved = approval_ids(db)
    return [event for event_id, event in candidates(state).items() if event_id in approved]


def muted(db):
    if not available(db):
        return True
    row = db.execute("SELECT muted FROM speech_control WHERE singleton=1").fetchone()
    return row is None or bool(row["muted"])


def initialize(db):
    for table in TABLES:
        db.execute(table)


def emit_state(path, settings, emit):
    with database(path, settings, write=False) as db:
        state = snapshot(db, settings, wall_time=timestamp())
        approved = approval_ids(db)
        spoken = ({row["event_id"] for row in db.execute("SELECT event_id FROM speech_claims")}
                  if available(db) else set())
        emit({"source": state["source"]["state"], "muted": muted(db), "eligible": [
            {"event_id": key, "approved": key in approved, "speech_claimed": key in spoken,
             "event": event["payload"]["event"], "issued": event["occurred_at"],
             "expires": event["payload"]["expires_at"], "official_text": event["payload"]["official_text"]}
            for key, event in candidates(state).items()
        ]})


def set_approval(db, state, event_id, approved, operator):
    if approved and event_id not in candidates(state):
        raise ValueError("Choose an eligible current NWS revision from presentation list.")
    if not approved and event_id not in approval_ids(db):
        raise ValueError("This revision has no active presentation approval.")
    db.execute(
        """INSERT INTO presentation_approvals VALUES (?, ?, ?, ?) ON CONFLICT(event_id) DO UPDATE SET
           approved=excluded.approved, changed_at=excluded.changed_at, operator=excluded.operator""",
        (event_id, approved, timestamp(), operator),
    )


def claim_speech(db, state):
    if muted(db):
        return None
    for event in approved_events(db, state):
        result = db.execute("INSERT OR IGNORE INTO speech_claims VALUES (?, ?)",
                            (event["event_id"], timestamp()))
        if result.rowcount:
            return event
    return None


def may_continue(path, settings, event):
    now = timestamp()
    if event["payload"]["expires_at"] <= now:
        return False
    with database(path, settings, write=False) as db:
        feed = db.execute("SELECT succeeded, failure FROM feed").fetchone()
        if not feed or not feed["succeeded"] or feed["failure"]:
            return False
        age = (datetime.fromisoformat(now) - datetime.fromisoformat(feed["succeeded"])).total_seconds()
        return (age < settings.stale_after and not muted(db)
                and event["event_id"] in approval_ids(db)
                and db.execute("""SELECT 1 FROM alerts AS a
                                 JOIN live_snapshot AS s ON s.singleton=1
                                 JOIN json_each(s.active_ids) AS feed ON feed.value = a.revision
                                 WHERE a.state='active' AND a.revision = ?""",
                               (event["payload"]["provider_alert_id"],)).fetchone() is not None)


def speak_text(executable, text, permitted):
    if not permitted():
        return "interrupted"
    with TemporaryFile() as stream:
        stream.write(text.encode("utf-8"))
        stream.seek(0)
        with subprocess.Popen([executable, "-b", "1", "--stdin"], stdin=stream) as player:
            deadline = monotonic() + 900
            try:
                while player.poll() is None:
                    if not permitted() or monotonic() >= deadline:
                        return "interrupted"
                    sleep(0.2)
                return "played" if player.returncode == 0 else "failed"
            finally:
                if player.poll() is None:
                    player.terminate()
                    try:
                        player.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        player.kill()
                        player.wait()


def speak(path, settings, watch, emit):
    if not settings.live.tts:
        raise ValueError("Enable weather.tts_enabled to use local speech.")
    executable = shutil.which("espeak-ng")
    if executable is None:
        raise ValueError("Install espeak-ng to use local speech.")
    # Keep one playback process per database. OS cleanup releases the lock on exit.
    with polling_lock(path, "speech"):
        while True:
            with database(path, settings, write=True) as db:
                initialize(db)
                state = snapshot(db, settings, wall_time=timestamp())
                event = claim_speech(db, state)
                is_muted = muted(db)
            if event:
                outcome = speak_text(executable, event["payload"]["official_text"],
                                     lambda: may_continue(path, settings, event))
                emit({"event_id": event["event_id"], "speech": outcome})
                if outcome == "failed":
                    return 2
            elif watch:
                sleep(2)
            else:
                emit({"speech": "muted" if is_muted else "idle"})
                return 0


def run_presentation(path, settings, args, emit):
    if not settings.live or not (settings.live.tts or settings.live.public_output):
        raise ValueError("Presentation requires a live profile with public output or TTS enabled.")
    action = args.presentation_command
    if action == "list":
        emit_state(path, settings, emit)
        return 0
    if action == "speak":
        with database(path, settings, write=False):
            pass
        try:
            return speak(path, settings, args.watch, emit)
        except KeyboardInterrupt:
            return 0
    with database(path, settings, write=True) as db:
        initialize(db)
        if action in ("mute", "unmute"):
            db.execute("INSERT OR REPLACE INTO speech_control VALUES (1, ?)", (action == "mute",))
            emit({"muted": action == "mute"})
        else:
            event_id = str(UUID(args.event_id))
            state = snapshot(db, settings, wall_time=timestamp()) if action == "approve" else {}
            set_approval(db, state, event_id, action == "approve", getuser())
            emit({"event_id": event_id, "approved": action == "approve"})
    return 0
