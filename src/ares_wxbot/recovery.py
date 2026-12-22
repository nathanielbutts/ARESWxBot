"""Bounded offline outbox pages and verified SQLite backup and restore."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import mkstemp
from time import monotonic
from uuid import UUID

from .collector import database, private
from .nws import utc

PAGE_BYTES = 4 * 1024 * 1024
SQLITE_MAX_INTEGER = 2**63 - 1
SIDECARS = ("-wal", "-shm", "-journal")


def record_cursor(sequence, event_id):
    return f"{sequence}:{event_id}"


def page_outbox(db, after, limit):
    if not 1 <= limit <= 500:
        raise ValueError("Outbox page limit must be between 1 and 500.")
    sequence = 0
    if after is not None:
        match = re.fullmatch(r"([1-9][0-9]{0,18}):([0-9a-f-]{36})", after)
        if not match:
            raise ValueError("Invalid outbox cursor. Copy next_cursor from the prior page.")
        sequence = int(match[1])
        try:
            event_id = str(UUID(match[2]))
        except ValueError:
            raise ValueError("Invalid outbox cursor. Copy next_cursor from the prior page.") from None
        if sequence > SQLITE_MAX_INTEGER or event_id != match[2]:
            raise ValueError("Invalid outbox cursor. Copy next_cursor from the prior page.")
        row = db.execute("SELECT event_id FROM outbox WHERE sequence = ?", (sequence,)).fetchone()
        if row is None or row["event_id"] != event_id:
            raise ValueError("Outbox cursor is absent from this database. Reconcile from an older cursor or the beginning.")
    items = []
    size = 0
    more = False
    next_cursor = after
    rows = db.execute(
        "SELECT sequence, event_id, envelope FROM outbox WHERE sequence > ? ORDER BY sequence LIMIT ?",
        (sequence, limit + 1),
    )
    for row in rows:
        record_size = len(row["envelope"].encode("utf-8"))
        if len(items) == limit or (items and size + record_size > PAGE_BYTES):
            more = True
            break
        items.append(json.loads(row["envelope"]))
        size += record_size
        next_cursor = record_cursor(row["sequence"], row["event_id"])
    return {"events": items, "next_cursor": next_cursor, "has_more": more}


def ensure_new_destination(path):
    files = [path, *(Path(str(path) + suffix) for suffix in SIDECARS)]
    if any(candidate.exists() or candidate.is_symlink() for candidate in files):
        raise FileExistsError(f"Choose a new SQLite destination without existing files: {path}")


def database_report(db):
    row = db.execute("SELECT sequence, event_id FROM outbox ORDER BY sequence DESC LIMIT 1").fetchone()
    event_count = db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
    return {"events": event_count, "next_cursor": record_cursor(*row) if row else None}


def verify_database(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("SQLite foreign-key check failed.")


def mute_restored_output(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    if "speech_control" in tables:
        db.execute("INSERT OR REPLACE INTO speech_control VALUES (1, 1)")
    if "presentation_approvals" in tables:
        restored_at = utc(datetime.now(timezone.utc).isoformat())
        db.execute("UPDATE presentation_approvals SET approved = 0, changed_at = ?, operator = ? WHERE approved = 1",
                   (restored_at, "restore"))


def copy_database(source, destination, settings, *, restoring=False):
    """Publish a checked snapshot atomically to a previously unused path."""
    source = source.absolute()
    destination = destination.absolute()
    source_path = source.resolve()
    destination_path = destination.resolve()
    if destination_path in {source_path, *(Path(str(source_path) + suffix) for suffix in SIDECARS)}:
        raise ValueError("Choose a destination separate from the source and its SQLite sidecars.")
    destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    private(destination.parent, stat.S_ISDIR)
    ensure_new_destination(destination)
    fd, temporary_name = mkstemp(prefix=".wxbot-snapshot-", dir=destination.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    locked_since = None

    def progress(status, remaining, total):
        nonlocal locked_since
        if status not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            locked_since = None
            return
        now = monotonic()
        if locked_since is None:
            locked_since = now
        elif now - locked_since >= 30:
            raise ValueError("Source database is busy. Retry the backup after the writer completes.")

    try:
        with database(source, settings, write=False) as original, closing(sqlite3.connect(temporary)) as copy:
            # The profile check opened a read transaction. Let the backup API
            # manage its own snapshot so a rollback-journal writer can continue.
            original.rollback()
            original.backup(copy, pages=256, progress=progress, sleep=0.2)
            # A standalone snapshot must not depend on any journal sidecar.
            copy.execute("PRAGMA journal_mode=DELETE")
            verify_database(copy)
            if restoring:
                with copy:
                    mute_restored_output(copy)
            report = database_report(copy)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        ensure_new_destination(destination)
        os.link(temporary, destination)
        temporary.unlink()
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return {**report, "path": str(destination), "operation": "restore" if restoring else "backup"}
    finally:
        temporary.unlink(missing_ok=True)
