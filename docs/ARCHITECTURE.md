# ARESWxBot — Technical architecture

## Mission
Collect, normalize and present authoritative regional weather information with clear freshness and provenance. Start with Warren County, Kentucky, then expand to configurable county groups.

## Context and data flow
```text
NWS/NOAA/USGS/local sensors → adapters → normalize + deduplicate + lifecycle → SQLite/outbox → dashboard / MQTT / approved TTS & OBS
```

## Shared platform
- Linux Mint/Debian; Python 3.11+ proposed baseline. Python virtualenv, pinned dependencies after validation, pytest, JSON Schema validation. Separate non-root systemd service user per bot, config in /etc/ares-bots/<bot>/, writable data in /var/lib/ares-bots/<bot>/, logs via journald. No automatic install or service activation in this package.
- FastAPI local dashboard/API (bind loopback by default), SQLite WAL with single writer or serialized writes; transactions, backups via SQLite backup API; configurable retention and disk quotas. MQTT via Mosquitto optional. Serve local assets; map layers cached or bundled where licensed. Use HTTPS/authenticated reverse proxy for remote access.
- Adapter interfaces produce normalized events; acquisition runs separately from slow analysis and UI. Bounded queues, retry/backoff/timeouts, health heartbeat, graceful shutdown, watchdog, monotonic timers for retries. Store sensitive recordings separately with access checks. No external AI required.
- API proposal: GET /health (including last successful source update, backlog, component status), GET /events?after=<opaque_cursor>&limit=100 (authenticated, stable pagination), GET /events/{event_id}. MQTT messages carry same envelope. Export/import JSONL for disconnected transfer. Use fixture/replay mode to test without weather internet or RF.
- Offline-first does not imply current external weather data offline: show last successful data and age, expiry and outage state; local capture, logging and review continue. No automatic transmit or emergency activation. Keep official procedures and human control authoritative.
- UI: timestamps in UTC internally, America/Chicago by default for Warren County; label local zone and UTC in exported reports. Configure scope, units, station IDs and source endpoints; never hardcode geography.


## Bot-specific design
### Adapters and state
Start with a configurable NWS alert feed for county FIPS/area; retain complete source payload separately and link provider IDs. Poll with timeouts, descriptive contact user agent, appropriate caching and backoff. Verify current endpoint, request limits and licensing before implementation. Track issue/update/cancel/expiry and references; preserve exact official text separately from summaries. Polygon intersections and county codes are complementary; unknown geometry must not be discarded solely for missing polygons.
Radar is a timestamped visual layer, not an alert decision engine. Separate official warnings from observations and forecasts. NOAA Weather Radio audio/SAME decoding is a future receive-only adapter; do not infer coverage or authenticity from tones alone. Cache last successful imagery with age overlay. Never silently replace official instruction wording with AI text.
### Presentation
Dashboard: alerts sorted by status/severity, county map with official geometry, source/issued/expiry times, stale-data banner, radar age, health panel. TTS reads verified official text; queue announcements by stable alert revision and avoid repeat spam. Public view only approved official material; no radio message integration here. OBS pulls a local browser view; YouTube is optional, not required for local service.
### Local configuration
County scope initial FIPS 21227; user can add other counties after verifying target jurisdictions. Internet sources need connectivity; local observations may continue when disconnected.

## Proposed implementation layout
```text
src/ares_wxbot/
  adapters/        # external data or device interfaces
  core/            # normalization, rules, health, lifecycle
  storage/         # schema migrations, outbox, evidence
  api/             # authenticated API
  ui/              # offline-capable dashboard
  main.py          # service entrypoint
tests/             # fixture, unit, integration and outage tests
deploy/            # systemd and installation/rollback instructions
```
The directories above describe the future implementation, not files that have already been built.

## Decisions to confirm during Phase 0
- Reference host CPU/RAM/storage; availability of receiver or Internet sources; operational test and production deployment locations.
- Retention policy, publication permissions, service-account owners, backup restore interval, access control and incident preservation rules.
- Alert latency, outage thresholds, maximum queue depth and disk budget; measure against reference hardware.
- Current official API/adapter interfaces and terms; lock compatible Python dependency versions once implementation is tested.
