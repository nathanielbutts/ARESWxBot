"""Replay exercises, poll NWS and retrieve committed events."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfoNotFoundError

from jsonschema.exceptions import ValidationError
import yaml

from . import __version__
from .collector import apply_step, database, snapshot
from .config import load_settings
from .dashboard import serve_dashboard
from .geometry import BOUNDARY_DATA
from .live import now_utc, run_poller
from .nws import utc
from .product_cache import enabled_products, view
from .presentation import run_presentation
from .recovery import copy_database, page_outbox

MAX_REPLAY_BYTES = 16 * 1024 * 1024


def replay_steps(path):
    with path.open("rb") as stream:
        content = stream.read(MAX_REPLAY_BYTES + 1)
    if len(content) > MAX_REPLAY_BYTES:
        raise ValueError("Replay file exceeds 16 MiB.")
    steps = json.loads(content.decode("utf-8"))
    if not isinstance(steps, list) or not steps:
        raise ValueError("Replay file must contain a nonempty JSON array of steps.")
    prepared = []
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Each replay step must be an object.")
        at, kind = utc(step.get("at")), step.get("kind")
        if kind == "poll":
            data = step.get("snapshot")
        elif kind == "failure":
            data = step.get("detail")
            if not isinstance(data, str) or not data.strip():
                raise ValueError("Failure steps require a description.")
        elif kind == "tick":
            data = None
        else:
            raise ValueError("Use a poll, failure or tick replay step.")
        if prepared and at < prepared[-1][0]:
            raise ValueError("Replay steps must be in chronological order.")
        prepared.append((at, kind, data))
    return prepared


def emit(value):
    print(json.dumps(value, ensure_ascii=True, allow_nan=False), flush=True)


def dashboard_port(raw):
    port = int(raw)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("expected a port between 0 and 65535")
    return port


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="ARESWxBot private alert collector")
    parser.add_argument("--version", action="version", version=f"ARESWxBot {__version__}")
    parser.add_argument("--config", type=Path, default=Path("config.example.yaml"))
    parser.add_argument("--db", type=Path, help="Override the configured database")
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser("replay", help="Replay a local JSON file using its UTC clock")
    replay.add_argument("fixture", type=Path)
    poll = commands.add_parser("poll", help="Fetch NWS alerts with a live-enabled profile")
    poll.add_argument("--once", action="store_true", help="Fetch one reconciliation cycle and exit")
    status = commands.add_parser("status", help="Show alerts and source health")
    status.add_argument("--at", help="Advance the exercise clock to an ISO timestamp")
    commands.add_parser("events", help="Read committed events as JSON Lines")
    backfill = commands.add_parser("backfill", help="Read a resumable JSON page from the local outbox")
    backfill.add_argument("--after", help="Cursor from the previous imported page")
    backfill.add_argument("--limit", type=int, default=100, metavar="COUNT", help="Maximum events per page (1–500)")
    backup = commands.add_parser("backup", help="Save a verified SQLite snapshot to a new path")
    backup.add_argument("destination", type=Path)
    restore = commands.add_parser("restore", help="Restore a snapshot to a new, unused database path")
    restore.add_argument("source", type=Path)
    web = commands.add_parser("dashboard", help="Open the read-only dashboard on loopback")
    web.add_argument("--port", type=dashboard_port, default=8101, help="Use 0 for a free port")
    web.add_argument("--boundaries", type=Path, help="Local county GeoJSON with GEOID and NAME properties")
    presentation = commands.add_parser("presentation", help="Review and control approved live output")
    actions = presentation.add_subparsers(dest="presentation_command", required=True)
    actions.add_parser("list", help="List eligible NWS products with exact wording and approval status")
    for action in ("approve", "revoke"):
        command = actions.add_parser(action)
        command.add_argument("event_id")
    actions.add_parser("mute", help="Stop local speech and hold further announcements")
    actions.add_parser("unmute", help="Allow approved local speech")
    speech = actions.add_parser("speak", help="Play approved NWS text with the local eSpeak NG engine")
    speech.add_argument("--watch", action="store_true", help="Wait for new approved revisions")
    args = parser.parse_args()

    try:
        settings = load_settings(args.config)
        path = args.db if args.db is not None else settings.database
        if args.command == "backfill":
            with database(path, settings, write=False) as db:
                result = page_outbox(db, args.after, args.limit)
            emit(result)
            return 0
        if args.command == "backup":
            emit(copy_database(path, args.destination, settings))
            return 0
        if args.command == "restore":
            emit(copy_database(args.source, path, settings, restoring=True))
            return 0
        if args.command == "presentation":
            return run_presentation(path, settings, args, emit)
        if args.command == "dashboard":
            credit = "County outlines from the local GeoJSON file." if args.boundaries else (
                "Warren County outline from U.S. Census Bureau TIGERweb, 2026 vintage."
            )
            serve_dashboard(path, settings, args.port, args.boundaries or BOUNDARY_DATA, credit)
            return 0
        if args.command == "poll":
            if settings.live is None:
                raise ValueError("NWS polling requires a live-enabled profile.")
            return run_poller(path, settings, args.once, emit)
        if args.command == "replay":
            if settings.live:
                raise ValueError("Fixture replay requires an exercise profile.")
            for at, kind, data in replay_steps(args.fixture):
                with database(path, settings, write=True) as db:
                    counts = apply_step(db, settings, at, kind, data)
                    result = snapshot(db, settings)
                for alert in result["alerts"]:
                    del alert["event"]
                emit({"step": kind, "counts": counts, **result})
        elif args.command == "status":
            if settings.live and args.at is not None:
                raise ValueError("--at is only available for the exercise clock.")
            wall_time = utc(now_utc().isoformat()) if settings.live else None
            with database(path, settings, write=args.at is not None) as db:
                if args.at is not None:
                    apply_step(db, settings, utc(args.at), "tick")
                result = snapshot(db, settings, wall_time=wall_time)
                if enabled_products(settings):
                    result["products"] = view(db, settings, wall_time)
            emit(result)
        else:
            with database(path, settings, write=False) as db:
                for row in db.execute("SELECT envelope FROM outbox ORDER BY sequence"):
                    emit(json.loads(row["envelope"]))
    except (OSError, sqlite3.Error, ValueError, OverflowError, RecursionError,
            ZoneInfoNotFoundError, ValidationError, yaml.YAMLError) as error:
        print(f"ARESWxBot: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
