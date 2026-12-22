# ARESWxBot

**Weather collection, official alert display and automated weather presentation**

Status: Phase 5 recovery and deployment tools (0.6.0). See the [design review](docs/PHASE_0.md) and [acceptance results](docs/ACCEPTANCE_CRITERIA.md).

Collect, normalize and present authoritative regional weather information with clear freshness and provenance. Start with Warren County, Kentucky, then expand to configurable county groups.

## Features and boundaries
- NWS alerts and official warning text, polygons and county filtering; forecasts and observations.
- SPC outlooks, radar, hydrologic data and local weather stations; NOAA Weather Radio receive-only fallback and APRS weather observations as later adapters.
- Local dashboard, optional OBS browser source and spoken announcements of verified official messages.
- No independent forecast or warning issuance; no all-clear inferred from a failed feed.

## Architecture
```text
NWS/NOAA/USGS/local sensors → adapters → normalize + deduplicate + lifecycle → SQLite/outbox → dashboard / MQTT / approved TTS & OBS
```
Runs independently; sibling projects exchange versioned events. Refer to [technical architecture](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md), [acceptance criteria](docs/ACCEPTANCE_CRITERIA.md) and [shared contract](shared/CONTRACT.md).

## Run a local exercise

From the repository root, use Python 3.11 or newer. Python 3.12 is the reference.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export PYTHONPATH=src

python -m ares_wxbot replay tests/fixtures/cancel-and-late-update.json
python -m ares_wxbot status | python -m json.tool
python -m ares_wxbot events
```

The first command with `replay` uses a synthetic NWS GeoJSON feed and prints one JSON result per step. Expect A1 to become active, A2 to supersede it, and A4 to cancel it. The later arrival of A3 resolves its reference while the alert remains canceled. `status` displays the alert with its original exercise text, the last successful poll, feed freshness, and any unresolved references. `events` prints committed internal exercise envelopes as JSON Lines.

Use a private database directory for each scenario. The default example stores state in `data/exercise/events.sqlite3` relative to the repository root. The initial profile uses Warren County (FIPS `21227`) and the `America/Chicago` display zone. Set `--config config.local.yaml` before the subcommand to use a different instance, area, county list, zone, database or staleness interval.

```bash
python -m ares_wxbot --db data/outage/events.sqlite3 replay tests/fixtures/expiry-during-outage.json
python -m ares_wxbot --db data/outage/events.sqlite3 status --at 2026-12-16T19:17:00Z
```

Replay steps supply the exercise clock. `status` uses the last recorded step time unless you use `--at` to advance it. Use a new database path to replay the full scenario again from its beginning. An empty snapshot refreshes source health without canceling a warning. A failed poll preserves the last success, and a missed freshness threshold appears as `stale`.

## Poll NWS for Warren County

Use the same virtual environment as the offline exercise. Copy the example to the Git-ignored local configuration file. If `config.local.yaml` already exists, edit it directly.

```bash
cp --update=none config.example.yaml config.local.yaml
```

Set `runtime.exercise_mode` to `false` and `weather.live_fetch_enabled` to `true`. Set `weather.contact_user_agent` to your application name and a real contact email or HTTPS URL you are comfortable sending to NWS. The default Warren County profile queries county UGC `KYC227` and public forecast UGC `KYZ071`. The first poll reads the active feed and the previous 24 hours of matching products. [NWS API documentation](https://www.weather.gov/documentation/services-web-api) · [NWS Louisville zone table](https://www.weather.gov/media/jkl/AOPweb.pdf)

```bash
PYTHONPATH=src python -m ares_wxbot --config config.local.yaml poll --once
PYTHONPATH=src python -m ares_wxbot --config config.local.yaml status | python -m json.tool
```

Check `source.state` and `source.last_success_at` first. A complete successful fetch sets the source state to `ok`; an empty response reports zero products. `nws_active_feed.products` contains the last complete active response, including products whose prior CAP messages are unavailable locally. The separate `alerts` projection tracks resolved issue, update, cancellation and expiry chains. Expiry is the age of an NWS message, and an empty or stale feed provides no all-clear. `history_gap` stays true if an outage exceeded the configured catch-up window.

For continuous foreground polling, drop `--once` and stop the process with Ctrl+C. The default interval is 60 seconds. The poller backs off after failures, honors `Retry-After`, and retains cached records. `poll --once` returns 2 on a failed fetch or reconciliation and 1 for a configuration or storage error. `status` works offline, and computes live freshness and expiry using the system clock. This CLI provides private output and keeps the live database at `data/live/events.sqlite3`, separate from exercises.

## Open the local weather dashboard

With the virtual environment you used for Phase 1 active, run this exercise from the repository root. Each run creates a fresh private exercise directory.

```bash
export PYTHONPATH=src
mkdir -p data
run_dir=$(mktemp -d data/dashboard.XXXXXX)
python -m ares_wxbot --db "$run_dir/events.sqlite3" replay tests/fixtures/dashboard-preview.json &&
python -m ares_wxbot --db "$run_dir/events.sqlite3" dashboard
```

Open the localhost URL printed in the terminal, usually `http://127.0.0.1:8101/`. The fixture shows one polygon-based warning and one county-coded advisory with no polygon. Use the county filter and expand either exercise message to view the source text.

For live data, run the Phase 1 poller in one terminal. Open the dashboard on the same machine using the same configuration and database in a second terminal:

```bash
PYTHONPATH=src python -m ares_wxbot --config config.local.yaml dashboard
```

The dashboard reads your existing SQLite database. It refreshes a live view every 30 seconds, shows the age of the last good fetch, and marks unavailable or stale data. The displayed time zone comes from the selected profile. Expired and canceled products appear in the recent history. If a product is missing its polygon, the card still shows any county evidence from the provider. The live view and exercise view use their respective databases.

Warren County's simplified U.S. Census Bureau outline is bundled for offline use. Supply another local county file with `dashboard --boundaries counties.geojson`. Use a WGS84 FeatureCollection with one Polygon or MultiPolygon per county and the properties `GEOID` and `NAME`. Only configured county FIPS are displayed. County matching uses provider codes and available local boundaries. [Census TIGERweb counties](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/State_County/MapServer/1)

Use `dashboard --port 0` for an available local port. Stop the dashboard with Ctrl+C. Rolling back the dashboard code requires no data migration. You can continue using the Phase 1 CLI against either database.

## Enable radar and observations

In your live `config.local.yaml`, add or change the product switches under the existing `weather:` section. Keep the Phase 1 live polling settings.

```yaml
weather:
  radar_enabled: true
  observations_enabled: true
  spc_enabled: true
  water_enabled: true
```

These switches are independent. For the single-county Warren profile, the defaults are the regional radar extent from `config.example.yaml`, station `KBWG`, the Bowling Green airport point for the SPC outlook, and the Barren River gauge `USGS-03314500`. When configuring another area, provide the enabled products' corresponding `radar_bbox`, `observation_station`, `spc_point`, or `water_gauge`. Coordinate arrays use longitude first. [NWS station identifier list](https://www.weather.gov/media/aviation/NWS%20TAF%20Sites.pdf) · [USGS station profile](https://waterdata.usgs.gov/monitoring-location/USGS-03314500)

Restart the poller and dashboard in their separate terminals using the same config. The existing commands continue to apply. `poll --once` also fetches the enabled products once and lists the source states in its JSON output.

| Panel | What the dashboard shows |
|---|---|
| Regional radar | Latest cached NOAA base-reflectivity frame, its product time and age, and county and alert outlines. A frame is stale after 15 minutes. |
| Station observations | Station, report time, temperature, dew point, wind and available quality codes. The NWS feed can also provide humidity and station pressure. Reports age after 90 minutes. |
| Day 1 convective outlook | SPC category at the configured point and the time window for that outlook. The pane marks upcoming and expired outlooks. |
| River observations | USGS gage height and discharge, with a timestamp and quality status for each reading. A gage or discharge value is stale after 60 minutes. |

The supplemental poller defaults to five minutes. The dashboard serves cached products locally and shows unknown values when a provider supplies no usable measurement. The station adapter can use a NOAA Aviation Weather Center METAR when the station request is unreachable or returns HTTP 403 or 404. The dashboard labels the source used. [NOAA radar imagery service](https://mapservices.weather.noaa.gov/eventdriven/rest/services/radar/radar_base_reflectivity_time/ImageServer) · [NWS API](https://www.weather.gov/documentation/services-web-api) · [NOAA Aviation Weather Center API](https://aviationweather.gov/data/api/) · [SPC outlooks](https://www.spc.noaa.gov/products/outlook/) · [USGS Water Data API](https://api.waterdata.usgs.gov/docs/)

## Use the offline radar basemap

The Warren County radar panel now includes a bundled south-central Kentucky reference map. Town labels sit above the NOAA radar returns. Major roads, rivers and lakes sit beneath the returns, with county and alert outlines above them. The map remains visible while a radar frame is unavailable. Its extent follows the configured radar frame. [Census transportation layers](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer) · [Census hydrography layers](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_PhysicalFeatures/MapServer/) · [Census incorporated places](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer/4)

## Approve live alerts for OBS or local speech

Both features are opt-in. Update the keys in the existing sections of your live `config.local.yaml`:

```yaml
runtime:
  public_output_enabled: true

weather:
  tts_enabled: true
```

Enable the feature you intend to use. Restart the dashboard after changing the public-output setting. In a terminal with your virtual environment active, define a shortcut and list eligible products:

```bash
export PYTHONPATH=src
wx() { python -m ares_wxbot --config config.local.yaml "$@"; }
wx presentation list
```

Review the official wording in the list. Approve one revision by copying its `event_id` into the command below. Every new revision requires its own approval. Revoke an approval with `wx presentation revoke EVENT_ID`.

```bash
wx presentation approve EVENT_ID
```

- **OBS.** With the dashboard running, add a Browser Source with Local file off. Set the URL to `http://127.0.0.1:8101/obs`, or use the port printed when your dashboard starts. Preview the scene before taking it live, particularly when a long NWS product needs more vertical space. The view refreshes every 15 seconds and displays only approved, current NWS products. [OBS Browser Source](https://obsproject.com/kb/Browser-Source)
- **Local speech.** Install the optional `espeak-ng` package on Linux Mint with `sudo apt install espeak-ng`. Speech starts muted. Run `wx presentation unmute`, then `wx presentation speak` to speak the approved queue on the default audio device. Add `--watch` to keep the speech process running for newly approved revisions. From another terminal, run `wx presentation mute` to stop playback and hold future announcements. The approval list indicates whether a revision has been claimed for speech. A claim is retained across restarts, including interrupted announcements. [eSpeak NG manual](https://manpages.debian.org/trixie/espeak-ng/espeak-ng.1.en.html)

A product must be an Actual, official NWS alert in the latest healthy active feed and the resolved current county projection. Cancellation, expiry, stale or degraded data, and revocation remove a product from presentation. OBS carries the approved alert view. Speech plays separately on the computer's default audio device.

## Back up and restore

Run from the repository root with `.venv` active. The following drill uses a new private directory on every run, including when repeated. It tests recovery without using your live database.

```bash
export PYTHONPATH=src
mkdir -p data
drill=$(mktemp -d data/recovery.XXXXXX)
python -m ares_wxbot --db "$drill/exercise.sqlite3" replay tests/fixtures/expiry-during-outage.json &&
python -m ares_wxbot --db "$drill/exercise.sqlite3" backup "$drill/saved.sqlite3" &&
python -m ares_wxbot --db "$drill/restored.sqlite3" restore "$drill/saved.sqlite3" &&
python -m ares_wxbot --db "$drill/restored.sqlite3" status
```

The backup and restore should report the same event count and cursor. Restore preserves committed events, provider revisions, cached imagery, and speech claims. The restored database starts muted and requires fresh approval before any Phase 4 output. A prior backup can be older than a receiver's checkpoint, so reconcile delivery before using the restored database as your live source.

For a live backup, set `--config config.local.yaml` before the command and run `backup data/backups/live-YYYYMMDD.sqlite3` with a unique filename. To check that snapshot, run `--config config.local.yaml --db data/restore-check/events.sqlite3 restore data/backups/live-YYYYMMDD.sqlite3` using a new destination. The backup can run while the database is in use. Keep a separate private copy of the matching configuration. [Python SQLite backup API](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)

## Resume an offline handoff

Use `backfill` for a bounded, read-only page of committed events. `events` remains the full JSONL export. For example, use the exercise database from the drill:

```bash
python -m ares_wxbot --db "$drill/exercise.sqlite3" backfill --limit 3 > "$drill/page.json"
python -c 'import json,sys; [print(json.dumps(event)) for event in json.load(sys.stdin)["events"]]'   < "$drill/page.json" > "$drill/page.jsonl"
```

Import the JSONL into the appropriate receiver. Save the returned `next_cursor` only after that page imports successfully. When `has_more` is true, rerun `backfill` with `--after` and that cursor. Reuse the last accepted cursor to check for events appended later. Replaying a page retains its wire event IDs. An outbox restored to an earlier or divergent point rejects a checkpoint it cannot match. Resume from a known earlier checkpoint or from the beginning.

## Add a county or run under systemd

For example, to configure a separate Warren and Simpson County profile, copy your settings to a private YAML file under `data/`. Give the new profile a distinct `instance_id`, `area_id`, and `runtime.live_database`. Use these county and forecast-zone mappings, and explicitly configure the location settings for any enabled radar, station, outlook, or river feed. The dashboard can also take a local county boundary file using `--boundaries`. [NWS Louisville forecast zone table](https://preview.weather.gov/media/jkl/AOPweb.pdf#page=6)

```yaml
area:
  area_id: us-ky-warren-simpson
  label: Warren and Simpson counties, Kentucky
  county_fips: ["21227", "21213"]
  nws_zones:
    "21227": ["KYC227", "KYZ071"]
    "21213": ["KYC213", "KYZ072"]
  timezone: America/Chicago
```

The optional [deployment guide](deploy/README.md) covers user-level systemd units for the poller and local dashboard, plus a 24-hour field verification procedure.

## Verify and roll back

```bash
(cd shared && sha256sum -c SHA256SUMS)
python tests/validate_events.py
PYTHONPATH=src python -m unittest discover -s tests -v
```

Install dependencies while connected or prepare an offline wheelhouse for your platform. Replay, status and the test suite run with networking disabled. The live adapter tests use synthetic HTTP responses. The first end-to-end NWS connectivity check is done with `poll --once`. The [fixture guide](tests/fixtures/) describes the supported replay input.

For rollback from Phase 5, stop any services and run the Phase 4 code with your existing database. For rollback from Phase 4, return to the Phase 3 code and use your existing live database. For rollback to the Phase 2 dashboard, use that code with the same live database. Phase 3 stores supplemental records in a separate SQLite table. For rollback to the offline Phase 1 build, use that code with the exercise configuration and database. Keep the live database for later inspection.

## Project organization
```text
CHATGPT_PROJECT_INSTRUCTIONS.md
README.md
config.example.yaml
docs/ARCHITECTURE.md
docs/ROADMAP.md
docs/ACCEPTANCE_CRITERIA.md
docs/PHASE_0.md
shared/event.schema.json
shared/examples/*.json
shared/CONTRACT.md
shared/SHA256SUMS
tests/validate_events.py
tests/fixtures/
src/ares_wxbot/
deploy/
.github/workflows/contract.yml
requirements.txt
requirements-dev.txt
.gitignore
```

## Operational disclaimer
Experimental ARES support tool, not an official ARRL or NWS product. No affiliation implied. Does not replace official warnings, emergency services or net control. Confirm policy and legal requirements before live monitoring, recording or redistribution. Choose a software license and review dependencies/third-party data terms before publishing. No license has been chosen on your behalf.
