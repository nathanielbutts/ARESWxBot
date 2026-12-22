# ARESWxBot — Technical architecture

## Mission
Collect, normalize and present authoritative regional weather information with clear freshness and provenance. Start with Warren County, Kentucky, then expand to configurable county groups.

## Context and data flow
```text
NWS/NOAA/USGS/local sensors → adapters → normalize + deduplicate + lifecycle → SQLite/outbox → dashboard / MQTT / approved TTS & OBS
```

## Phase 1 offline collector

- The CLI replays synthetic NWS alert GeoJSON snapshots with an explicit UTC clock. It normalizes NWS message types and preserves alert description text and the original feature fields in SQLite. The mock accepts complete snapshots, failed polls and clock ticks. NWS documents its CAP alert service and available API formats. [NWS Alerts Web Service](https://www.weather.gov/documentation/services-web-alerts)
- Within an exercise profile, the provider feature ID is the revision key. The SHA-256 digest covers canonical feature JSON. A retry retains the wire UUID and outbox record. A conflicting digest preserves the first revision and appears in private diagnostics. The revision and pending outbox entry commit together. The outbox has a read-only JSONL command.
- A projection rooted at a county-matched issue uses explicit references and provider sent timestamps. An update requires a single resolved root and strictly earlier references. A cancel can close any known referenced roots while missing references remain open for review. Older arrivals leave terminal states intact. An alert with no expiry requires review. With a known expiry, the clock marks expiry in local state, even during an outage.
- County selection uses NWS-style SAME codes. Optional GeoJSON polygons are retained with coordinate bounds checks. Zone-only alerts with no matching county evidence require review. Polygon intersection, UGC mapping and conflicting geographic evidence remain open. Nonmatching alerts remain available in the internal replay record, outside the active projection.
- Failed or malformed polls preserve the last good fetch time. A complete empty snapshot refreshes health and leaves current alert states intact. The CLI distinguishes stale, fresh and unknown feed freshness from the state of any alert. Output from fixtures is exercise-only, internal and unverified. Unknown provider status remains visible for review without affecting alert state.
- SQLite uses one transaction per step and serializes writers. The database is bound to the configured instance, area ID, and county list. Phase 1 tests use Linux and temporary private databases. Production acquisition, interval scheduling, performance measurements and retention remain future work.

## Phase 1 live NWS adapter

- The opt-in collector requests GeoJSON from the NWS Alerts endpoint for configured county and public forecast UGCs. Each cycle reads active products and a bounded historical window, with a ten-minute overlap behind the last complete poll. Both collections must be retrieved and validated before advancing the watermark or replacing the cached active products. Pagination follows the NWS origin within page, response size and time budgets. A persistent history-gap indicator records an outage longer than the lookback window. [NWS API reference](https://www.weather.gov/documentation/services-web-api)
- County evidence comes from SAME and configured UGCs. Conflicting scope stays in review. Explicit CAP cancellations and county-matched updates with only a P-VTEC CAN action can terminate linked chains. Mixed VTEC cancellations require review. CAP product expiry ages the stored message. It does not establish the end of the hazard. [NWS CAP training](https://www.weather.gov/media/wrn/calendar/2023NWS-CAP-User-Training.pdf) · [NWS VTEC directive](https://www.weather.gov/media/directives/010_pdfs/pd01017003curr.pdf)
- Actual NWS messages from the HTTPS adapter carry `official_source` and their product URL. Description and available instruction text are preserved. Tests and exercise messages stay outside the live database. Live and exercise profiles have separate SQLite identities and default paths. Committed events use the same wire contract.
- One foreground writer polls per live database. Failed fetches preserve cache and last success. The scheduler backs off and honors a provider retry delay. Health and expiry continue to age offline. The active response is retained alongside the lifecycle projection to show current products with unavailable earlier messages. Full VTEC reconciliation, retention and service management remain future work.

## Phase 2 local dashboard

- The HTTP server binds to IPv4 loopback. The dashboard opens the same profile database read-only and loads local assets. The live page refreshes every 30 seconds while visible unless the operator pauses it. An exercise page uses the stored scenario clock. The browser does not contact NWS during dashboard loading or refresh.
- The alert list shows provider text and issued, effective, and product-expiry times in the configured zone. Current, scheduled, review, and recent expired or canceled products have distinct sections. Feed state, the latest successful fetch, elapsed age and reconciliation gaps stay visible when no current products are listed.
- The map tests regional WGS84 polygon intersection against locally configured county boundaries. Provider codes remain valid county evidence when geometry is missing. Text identifies county codes, polygon overlap, or conflicting evidence. A polygon-only lifecycle is derived for the dashboard by reusing the collector's reference graph with the local intersection as scope evidence. The collector's saved events and state remain intact. The same view handles a linked cancellation of an alert identified by its polygon.
- The bundled simplified Warren County boundary uses Census TIGERweb, January 1, 2026 vintage, GEOID 21227. The view is for county-level alert context. [Census TIGERweb county layer](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1) · [Source GeoJSON query](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1/query?where=GEOID%3D%2721227%27&outFields=GEOID%2CNAME&outSR=4326&geometryPrecision=5&maxAllowableOffset=0.002&f=geojson)

## Phase 3 supplemental products

- The live poller schedules optional NOAA and USGS requests separately from the alert cycle. It limits response size and request time, retains earlier samples on errors and respects provider retry delays in continuous mode. The dashboard and status command read cached samples locally.
- The radar adapter queries the NOAA MRMS raster catalog within a configured extent. It then exports the selected raster by ID at its provider timestamp. The bounded PNG and its metadata are stored in one SQLite write. The browser loads the frame by a content key so its displayed timestamp corresponds to that image. [NOAA time-enabled radar service](https://mapservices.weather.noaa.gov/eventdriven/rest/services/radar/radar_base_reflectivity_time/ImageServer)
- NWS station data provide per-measurement quality codes where available. The adapter converts supported units and treats missing, rejected, questioned and unsupported readings as unknown. A NOAA Aviation Weather Center METAR can supply temperature, dew point and wind with its own timestamp and provenance. [NWS observation API](https://www.weather.gov/documentation/services-web-api) · [MADIS quality descriptors](https://madis.ncep.noaa.gov/madis_sfc_qc_notes.shtml)
- SPC Day 1 uses the highest categorical polygon covering the configured point, retaining issue and validity times. The USGS adapter takes the latest stage and discharge from the configured gauge and preserves approval status, qualifiers and per-metric timestamps. A product with no usable timestamp remains unavailable. [SPC outlooks](https://www.spc.noaa.gov/products/outlook/) · [USGS continuous data schema](https://api.waterdata.usgs.gov/ogcapi/v0/collections/latest-continuous/schema?f=html)
- Supplemental samples are display data stored by source and configured target. A failed product fetch changes its own status. Alert envelopes, lifecycle decisions, and the shared schema continue to use the Phase 1 contract.

## Phase 4 reference map and approved outputs

- The radar renderer loads a bundled WGS84 extract from Census TIGERweb. The local extent is `[-87.4, 36.25, -85.45, 37.7]`. Incorporated place labels use Census internal points. Line and water layers use simplified TIGERweb geometry. Base shapes render beneath the transparent NOAA frame, and markers and alert outlines render above it. [Transportation layers 1 and 3](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer) · [Hydrography layers 10 and 12](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_PhysicalFeatures/MapServer/) · [Incorporated places layer 4](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer/4)
- The operator approves an eligible alert revision by UUID. The projection requires a healthy feed, a matching county, an unexpired Actual NWS product in the latest active snapshot and a resolved current alert. The local OBS route queries eligibility and approval on each refresh. Exact source text is HTML-escaped and rendered with its line breaks. An unavailable feed suppresses approved products until recovery.
- Speech takes the same approved text on standard input to eSpeak NG. A durable SQLite claim precedes each local playback attempt. The watch process checks mute, revocation, expiry, feed freshness and resolved active status during playback. Approved items and speech status are confined to the live database. The speech engine runs only in the explicitly started presentation command.

## Phase 5 recovery and deployment

- Backfill pages use the committed SQLite outbox sequence and the corresponding event UUID as a cursor. The receiver can replay pages using existing wire IDs. A restored database checks that the cursor still refers to the same event before advancing. The full JSONL export remains available.
- The SQLite backup API captures committed state. The snapshot is checked for integrity and foreign keys, then published atomically at a new owner-only path. Restore checks the same application profile, preserves event IDs and speech claims, and resets presentation approvals and mute. [Python SQLite backup API](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)
- User-level systemd units run the existing foreground commands. The dashboard binds to loopback, and speech participation stays under its separate operator command. The field drill records uptime, restarts and disk usage. [systemd service restart behavior](https://www.freedesktop.org/software/systemd/man/256/systemd.service.html)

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
The Phase 1 exercise CLI currently lives in `__main__.py`, with `nws.py`, `collector.py`, and `config.py` handling normalization, storage and configuration. The proposed directories describe later service work.

## Decisions to confirm during Phase 0
- Reference host CPU/RAM/storage; availability of receiver or Internet sources; operational test and production deployment locations.
- Retention policy, publication permissions, service-account owners, backup restore interval, access control and incident preservation rules.
- Alert latency, outage thresholds, maximum queue depth and disk budget; measure against reference hardware.
- Current official API/adapter interfaces and terms; lock compatible Python dependency versions once implementation is tested.
