"""Transactional collector, provider revision graph and local outbox."""
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker

from .nws import encoded, parse_poll, utc

APPLICATION_ID = 0x41525758
SCHEMA = Path(__file__).resolve().parents[2] / "shared" / "event.schema.json"
FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=ValueError)
def wire_time(value):
    return not isinstance(value, str) or utc(value) == value


VALIDATOR = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")), format_checker=FORMATS)

TABLES = (
    """CREATE TABLE profile (settings TEXT NOT NULL)""",
    """CREATE TABLE revisions (
        id TEXT PRIMARY KEY, sent TEXT NOT NULL, scope TEXT NOT NULL,
        digest TEXT NOT NULL, raw TEXT NOT NULL, envelope TEXT NOT NULL
    )""",
    """CREATE TABLE outbox (
        sequence INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, envelope TEXT NOT NULL
    )""",
    """CREATE TABLE conflicts (
        provider_id TEXT NOT NULL, digest TEXT NOT NULL, detected_at TEXT NOT NULL,
        PRIMARY KEY (provider_id, digest)
    )""",
    """CREATE TABLE alerts (
        root TEXT PRIMARY KEY REFERENCES revisions(id),
        revision TEXT NOT NULL REFERENCES revisions(id), state TEXT NOT NULL,
        expired_at TEXT
    )""",
    """CREATE TABLE feed (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        clock TEXT NOT NULL, succeeded TEXT, failure TEXT
    )""",
)


def private(path, expected):
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or not expected(info.st_mode):
        raise ValueError(f"{path} must be owned by you with no group or other access.")


@contextmanager
def database(path, settings, *, write):
    if write:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    private(path.parent, stat.S_ISDIR)
    if write and not path.exists():
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
    private(path, stat.S_ISREG)
    identity = [settings.instance, settings.area, settings.counties]
    if settings.live:
        identity.extend(["live", settings.live.zones])
    profile = encoded(identity)
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode={mode}", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        application = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if write and (application, version) == (0, 0):
            if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("Database already belongs to another application.")
            for statement in TABLES:
                db.execute(statement)
            if settings.live:
                db.execute("""CREATE TABLE live_snapshot (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    active_ids TEXT NOT NULL, history_start TEXT NOT NULL, history_gap INTEGER NOT NULL
                )""")
            db.execute("INSERT INTO profile VALUES (?)", (profile,))
            db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
        elif (application, version) != (APPLICATION_ID, 1):
            raise ValueError("Unsupported ARESWxBot database format.")
        elif db.execute("SELECT settings FROM profile").fetchone()[0] != profile:
            raise ValueError("Use a separate database for this mode, instance and county profile.")
        yield db


def envelope(settings, kind, occurred, recorded, payload, *, source_id=None,
             counties=(), geometry=None, supersedes=None):
    exercise = settings.live is None
    origin = "nws-exercise-fixture" if exercise else "nws-api"
    source = {"bot": "ARESWxBot", "instance_id": settings.instance, "origin": origin}
    if source_id is not None:
        source["origin_id"] = source_id
    area = {"area_id": settings.area, "label": settings.label,
            "location_basis": "official" if counties or geometry else "unknown"}
    if counties:
        area["county_fips"] = counties
    if geometry is not None:
        area["geometry"] = geometry
    verification = "official_source" if not exercise and kind == "weather.alert" else "unverified"
    event = {"schema_version": "1.0.0", "event_id": str(uuid4()), "event_type": kind,
             "occurred_at": occurred, "recorded_at": recorded, "source": source, "area": area,
             "verification": verification, "visibility": "internal", "is_exercise": exercise,
             "payload": payload}
    if supersedes is not None:
        event["supersedes"] = supersedes
    return event


def enqueue(db, event):
    VALIDATOR.validate(event)
    db.execute("INSERT INTO outbox (event_id, envelope) VALUES (?, ?)",
               (event["event_id"], encoded(event)))


def store_poll(db, revisions, now, settings):
    counts = {"inserted": 0, "duplicates": 0, "conflicts": 0}
    for revision in revisions:
        digest = sha256(revision.raw.encode()).hexdigest()
        if settings.live:
            # GeoJSON wrappers can differ between the active and historical collections.
            feature = json.loads(revision.raw)
            content = [feature.get("geometry"), feature["properties"]]
            digest = sha256(encoded(content).encode()).hexdigest()
        previous = db.execute("SELECT digest FROM revisions WHERE id = ?", (revision.identity,)).fetchone()
        if previous:
            if previous["digest"] == digest:
                counts["duplicates"] += 1
            else:
                db.execute("INSERT OR IGNORE INTO conflicts VALUES (?, ?, ?)",
                           (revision.identity, digest, now))
                counts["conflicts"] += 1
            continue
        predecessor = None
        refs = revision.payload["references"]
        if len(refs) == 1 and revision.payload["action"] in ("update", "cancel"):
            row = db.execute("SELECT envelope FROM revisions WHERE id = ? AND sent < ?",
                             (refs[0], revision.sent)).fetchone()
            if row:
                predecessor = json.loads(row["envelope"])["event_id"]
        event = envelope(
            settings, "weather.alert", revision.sent, now, revision.payload,
            source_id=revision.identity, counties=list(revision.counties),
            geometry=revision.geometry, supersedes=predecessor,
        )
        enqueue(db, event)
        db.execute("INSERT INTO revisions VALUES (?, ?, ?, ?, ?, ?)",
                   (revision.identity, revision.sent, revision.scope, digest, revision.raw, encoded(event)))
        counts["inserted"] += 1
    return counts


def revision_graph(db, live=False, *, geographic_matches=()):
    rows = db.execute("SELECT id, sent, scope, envelope FROM revisions ORDER BY sent, id")
    revisions = {row["id"]: (row["sent"], row["scope"], json.loads(row["envelope"])["payload"])
                 for row in rows}
    ancestors = {}
    heads = {}
    canceled = {}
    review = []
    for identity, (sent, scope, payload) in revisions.items():
        if scope == "unknown" and identity in geographic_matches:
            scope = "matched"
        refs = payload["references"]
        missing = [ref for ref in refs if ref not in revisions]
        invalid = [ref for ref in refs if ref in revisions and revisions[ref][0] >= sent]
        roots = set().union(*(ancestors.get(ref, ()) for ref in refs if ref not in invalid))
        action = payload["action"]
        reasons = []
        if missing:
            reasons.append("missing_reference")
        if invalid:
            reasons.append("nonpreceding_reference")
        if payload["status"] == "unknown":
            reasons.append("unknown_status")
        elif scope in ("geography_conflict", "ambiguous_cancel"):
            reasons.append(scope)
        elif action == "issue" and scope == "matched":
            ancestors[identity] = {identity}
            heads[identity] = identity
        elif action == "issue" and scope == "unknown":
            reasons.append("unknown_scope")
        elif action == "cancel" and roots and not invalid and (not live or scope != "outside"):
            ancestors[identity] = roots
            for root in roots:
                canceled.setdefault(root, identity)
        elif (action == "update" and scope != "outside" and len(roots) == 1
              and not invalid and all(ref in ancestors for ref in refs)):
            root = next(iter(roots))
            ancestors[identity] = roots
            heads[root] = identity
        elif action in ("update", "cancel"):
            reasons.append("unresolved_or_ambiguous_chain")
        if reasons:
            review.append({"provider_id": identity, "reasons": reasons,
                           "missing_references": missing, "invalid_references": invalid})
    return revisions, heads, canceled, review


def project(db, now, settings):
    revisions, heads, canceled, _ = revision_graph(db, settings.live is not None)
    active_ids = set()
    if settings.live:
        latest = db.execute("SELECT active_ids FROM live_snapshot").fetchone()
        if latest:
            active_ids.update(json.loads(latest["active_ids"]))
    previous = {row["root"]: row for row in db.execute("SELECT * FROM alerts")}
    for root, head in heads.items():
        sent, _, payload = revisions[head]
        old = previous.get(root)
        expired_at = old["expired_at"] if old else None
        if old and old["state"] == "canceled":
            revision, state = old["revision"], "canceled"
        elif root in canceled:
            revision, state = canceled[root], "canceled"
        elif expired_at is not None and not (
            head in active_ids and sent > revisions[old["revision"]][0]
        ):
            revision, state = old["revision"], "expired"
        elif payload.get("expires_at") and payload["expires_at"] <= now:
            revision, state, expired_at = head, "expired", now
        elif payload.get("effective_at", sent) > now:
            revision, state = head, "scheduled"
        else:
            revision, state = head, "active" if payload.get("expires_at") else "needs_review"
            expired_at = None
        db.execute(
            """INSERT INTO alerts VALUES (?, ?, ?, ?)
               ON CONFLICT(root) DO UPDATE SET revision=excluded.revision, state=excluded.state,
               expired_at=excluded.expired_at""", (root, revision, state, expired_at),
        )


def health(feed, at, stale_after):
    last = feed["succeeded"] if feed else None
    failure = feed["failure"] if feed else None
    age = (datetime.fromisoformat(at) - datetime.fromisoformat(last)).total_seconds() if last else None
    freshness = "unknown" if age is None else "stale" if age >= stale_after else "fresh"
    state = "offline" if freshness == "stale" or last is None else "degraded" if failure else "ok"
    return {"state": state, "freshness": freshness, "last_success_at": last,
            "age_seconds": age, "last_failure": failure}


def snapshot(db, settings, *, wall_time=None):
    feed = db.execute("SELECT * FROM feed").fetchone()
    at = feed["clock"] if feed else None
    if wall_time is not None:
        at = max(at or wall_time, wall_time)
    result = health(feed, at, settings.stale_after)
    alerts = []
    for row in db.execute(
        """SELECT alerts.*, revisions.envelope FROM alerts
           JOIN revisions ON revisions.id = alerts.revision ORDER BY root"""
    ):
        event = json.loads(row["envelope"])
        state = row["state"]
        if wall_time is not None:
            expires = event["payload"].get("expires_at")
            if state in ("active", "scheduled") and expires and expires <= at:
                state = "expired"
            elif state == "scheduled" and event["payload"].get("effective_at", event["occurred_at"]) <= at:
                state = "active" if expires else "needs_review"
        alerts.append({"root": row["root"], "revision": row["revision"], "state": state,
                       "expiry_recorded_at": row["expired_at"], "event": event})
    _, _, _, review = revision_graph(db, settings.live is not None)
    status = {"exercise": settings.live is None, "area_id": settings.area, "timezone": settings.zone.key,
            "as_of": at,
            "as_of_local": datetime.fromisoformat(at).astimezone(settings.zone).isoformat() if at else None,
            "source": result, "alerts": alerts, "review": review}
    if settings.live:
        latest = db.execute("SELECT * FROM live_snapshot").fetchone()
        products = []
        if latest:
            for identity in json.loads(latest["active_ids"]):
                row = db.execute("SELECT envelope, scope FROM revisions WHERE id = ?", (identity,)).fetchone()
                event = json.loads(row["envelope"])
                expires = event["payload"].get("expires_at")
                current = None if expires is None else expires > at
                products.append({"county_scope": row["scope"], "product_unexpired": current, "event": event})
        status["nws_active_feed"] = {
            "products": products,
            "history_start": latest["history_start"] if latest else None,
            "history_gap": bool(latest["history_gap"]) if latest else None,
        }
    return status


def apply_step(db, settings, now, kind, data=None):
    old = db.execute("SELECT * FROM feed").fetchone()
    if old and now < old["clock"]:
        if settings.live is None:
            raise ValueError("Replay clock cannot move backwards. Use a new exercise database.")
        now = old["clock"]
    last = old["succeeded"] if old else None
    failure = old["failure"] if old else None
    counts = {"inserted": 0, "duplicates": 0, "conflicts": 0}
    if kind == "poll" or kind == "live_poll":
        try:
            if kind == "live_poll":
                active = parse_poll(data.active, settings.counties, settings.live)
                history = parse_poll(data.history, settings.counties, settings.live)
                revisions = sorted(
                    (row for row in active + history if row.payload["status"] == "actual"),
                    key=lambda row: (row.sent, row.identity),
                )
            else:
                revisions = parse_poll(data, settings.counties)
            if any(revision.sent > now for revision in revisions):
                raise ValueError("Provider sent time is later than the collector clock.")
        except (ValueError, OverflowError) as error:
            failure = str(error)
        else:
            counts = store_poll(db, revisions, now, settings)
            if counts["conflicts"]:
                failure = "Conflicting content for a previously stored provider ID."
            else:
                last, failure = now, None
                if kind == "live_poll":
                    ids = list(dict.fromkeys(row.identity for row in active if row.payload["status"] == "actual"))
                    db.execute(
                        """INSERT INTO live_snapshot VALUES (1, ?, ?, ?)
                           ON CONFLICT(singleton) DO UPDATE SET active_ids=excluded.active_ids,
                           history_start=excluded.history_start,
                           history_gap=MAX(live_snapshot.history_gap, excluded.history_gap)""",
                        (encoded(ids), data.history_start, data.history_gap),
                    )
    elif kind == "failure":
        failure = data
    elif kind != "tick":
        raise ValueError("Use a poll, failure or tick replay step.")
    current = health({"succeeded": last, "failure": failure}, now, settings.stale_after)
    fields = ("state", "freshness", "last_success_at", "last_failure")
    previous = health(old, old["clock"], settings.stale_after) if old else None
    if previous is None or any(current[key] != previous[key] for key in fields):
        component = "nws-api" if settings.live else "nws-fixture"
        prefix = "NWS" if settings.live else "Exercise"
        payload = {"component": component, "state": current["state"],
                   "detail": f"{prefix} feed freshness: {current['freshness']}."}
        if last is not None:
            payload["last_success_at"] = last
        enqueue(db, envelope(settings, "system.health", now, now, payload))
    db.execute("INSERT OR REPLACE INTO feed VALUES (1, ?, ?, ?)", (now, last, failure))
    project(db, now, settings)
    return counts
