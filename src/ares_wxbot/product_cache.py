"""Atomically cache supplemental samples and keep source freshness independent."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
import sys
from time import monotonic

from .collector import database
from .nws import encoded, utc
from .products import ProductError

TABLE = """CREATE TABLE IF NOT EXISTS supplemental_products (
    source TEXT NOT NULL,
    scope TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    problem TEXT,
    observed_at TEXT,
    payload TEXT,
    image BLOB,
    image_key TEXT,
    PRIMARY KEY (source, scope)
)"""
MAX_AGE = {"radar": 15 * 60, "observations": 90 * 60, "water": 60 * 60}


def enabled_products(settings):
    return settings.live.products.sources() if settings.live and settings.live.products else {}


def available(db):
    return db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'supplemental_products'"
    ).fetchone() is not None


def age_seconds(observed, at):
    return max(0, int((datetime.fromisoformat(at) - datetime.fromisoformat(observed)).total_seconds()))


def view(db, settings, at):
    sources = enabled_products(settings)
    table_exists = bool(sources) and available(db)
    result = {}
    for source, scope in sources.items():
        row = db.execute(
            """SELECT attempted_at, problem, observed_at, payload, image_key
               FROM supplemental_products WHERE source = ? AND scope = ?""",
            (source, encoded(scope)),
        ).fetchone() if table_exists else None
        if row is None:
            result[source] = {"state": "unavailable", "scope": scope}
            continue
        observed = row["observed_at"]
        payload = json.loads(row["payload"]) if row["payload"] else None
        age = age_seconds(observed, at) if observed else None
        if observed is None:
            state = "unavailable"
        elif source == "spc":
            if at >= payload["valid_until"]:
                state = "stale"
            elif at < payload["valid_from"]:
                state = "upcoming"
            else:
                state = "degraded" if row["problem"] else "current"
        elif age >= MAX_AGE[source]:
            state = "stale"
        else:
            state = "degraded" if row["problem"] else "current"
        result[source] = {"state": state, "scope": scope, "observed_at": observed, "age_seconds": age,
                          "problem": row["problem"], "attempted_at": row["attempted_at"],
                          "payload": payload, "image_key": row["image_key"]}
    return result


def radar_image(db, settings, key):
    bbox = enabled_products(settings).get("radar")
    if bbox is None or not available(db):
        return None
    row = db.execute(
        "SELECT image FROM supplemental_products WHERE source = 'radar' AND scope = ? AND image_key = ?",
        (encoded(bbox), key),
    ).fetchone()
    return row["image"] if row else None


def commit_sample(db, source, scope, attempted, sample, problem):
    db.execute(TABLE)
    scope = encoded(scope)
    current = db.execute(
        "SELECT attempted_at, observed_at FROM supplemental_products WHERE source = ? AND scope = ?",
        (source, scope),
    ).fetchone()
    if current and attempted < current["attempted_at"]:
        return
    if (current and sample and current["observed_at"]
            and sample.observed_at < current["observed_at"]):
        sample, problem = None, "Provider returned an older sample. Showing the cached product."
    if sample is None:
        db.execute(
            """INSERT INTO supplemental_products (source, scope, attempted_at, problem)
               VALUES (?, ?, ?, ?) ON CONFLICT(source, scope) DO UPDATE SET
               attempted_at = excluded.attempted_at, problem = excluded.problem""",
            (source, scope, attempted, problem),
        )
        return
    image_key = None
    if sample.image:
        image_key = sha256(sample.observed_at.encode() + sample.image).hexdigest()
    db.execute(
        """INSERT INTO supplemental_products VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
           ON CONFLICT(source, scope) DO UPDATE SET attempted_at = excluded.attempted_at,
           problem = NULL, observed_at = excluded.observed_at, payload = excluded.payload,
           image = excluded.image, image_key = excluded.image_key""",
        (source, scope, attempted, sample.observed_at, encoded(sample.payload), sample.image, image_key),
    )


def collect_product(path, settings, client, source, scope, clock=None):
    if clock is None:
        clock = lambda: datetime.now(timezone.utc)
    sample = None
    problem = None
    retry_after = None
    try:
        sample = getattr(client, source)(scope)
    except ProductError as error:
        problem = str(error)
        retry_after = error.retry_after
    except (ValueError, TypeError, OverflowError, RecursionError):
        problem = "Provider returned invalid product data."
    now = clock()
    attempted = utc(now.isoformat())
    if sample and (datetime.fromisoformat(sample.observed_at) - now).total_seconds() > 120:
        sample, problem = None, "Provider timestamp is ahead of the collector clock."
    with database(path, settings, write=True) as db:
        commit_sample(db, source, scope, attempted, sample, problem)
    return retry_after


def refresh_once(path, settings, client):
    for source, scope in enabled_products(settings).items():
        collect_product(path, settings, client, source, scope)


def refresh_periodically(path, settings, client, stop, retry_delay):
    sources = enabled_products(settings)
    due = dict.fromkeys(sources, 0.0)
    interval = settings.live.products.interval
    while not stop.is_set():
        for source, scope in sources.items():
            if stop.is_set():
                return
            if monotonic() < due[source]:
                continue
            retry_after = None
            try:
                retry_after = collect_product(path, settings, client, source, scope)
            except (OSError, sqlite3.Error, ValueError) as error:
                print(f"ARESWxBot {source} cache: {error}", file=sys.stderr, flush=True)
            delay = retry_delay(retry_after, datetime.now(timezone.utc))
            due[source] = monotonic() + max(interval, delay)
        stop.wait(max(0, min(due.values()) - monotonic()))
