# ARESWxBot — Acceptance test plan

Track ID, setup, steps, observed results, pass/fail, evidence, operator and date. Never exercise live emergency notifications without coordination.

## Phase 1 exercise results

The shared validator and four CLI integration tests passed on Linux x86-64, Python 3.12.16, jsonschema 4.26.0 and PyYAML 6.0.3 in an isolated network namespace.

| Case | Observed result |
|---|---|
| Shared contract | Six examples validated, seven negative mutations rejected and shared file hashes matched. |
| Issue and cancellation | A2 superseded A1, its retry kept the original event ID, and A4 canceled the chain. A3 resolved after late arrival and the projection stayed canceled. |
| Expiry and health | Source failure retained last success, an empty snapshot kept the alert active, and the alert expired using the replay clock. At 300 seconds the feed showed stale. Expiry survived restart and replays. A complete reconciliation restored healthy feed status. |
| Exercise and scope | Warren County SAME matched without geometry. An out-of-county fixture stayed outside the alert projection. Unknown and Actual provider statuses stayed in exercise review with no lifecycle change. |
| Malformed and conflicting input | A malformed snapshot and changed content under an existing ID preserved both the cached alert and last successful fetch time. |
| Sibling handoff | ARESemcommBot imported nine exercise envelopes from the cancellation replay. A second import recognized all nine as duplicates. |

## Phase 1 live adapter results

Five tests with simulated HTTP passed in the same isolated environment. They covered Warren County UGC query parameters, request headers, pagination, duplicate records across collections, profile isolation, HTTP 429 and 503, timeouts, malformed JSON, cached status, cancellation via history, and a persistent backfill-gap marker.

A successful request to the public NWS endpoint remains to be verified from a connected host. Complete VTEC interpretation, Raspberry Pi measurements and operational gates remain open.

## Phase 2 dashboard results

Fourteen automated tests passed on Linux x86-64 using Python 3.12.16. Dashboard tests cover the read-only database path, filtering two configured counties, the Warren County polygon intersection, a product without geometry, hole and containment cases, stale and degraded data, expiry, and cancellation of a polygon-only product. Existing replay, live adapter and shared contract checks also passed.

Chromium verified the exercise and simulated live views at desktop and mobile widths. The county filter, text alternative, message expansion, live refresh to a stale state and keyboard focus retention worked. The browser made requests only to the local server during these checks.

## Phase 3 product results

Twenty automated tests passed on Linux x86-64 with Python 3.12.16. The supplemental cases cover matching NOAA raster image and time, stale and unavailable states, retained cached bytes after HTTP 429 and older data, station unit conversion and quality rejection, METAR fallback, SPC point-in-polygon selection and validity, and USGS stage and discharge quality. The shared contract and earlier phase tests also passed.

Chromium showed a cached radar frame at desktop and mobile widths and marked it stale after a refresh. The dashboard loaded its assets and frame from loopback. A connected `poll --once` also cached all four supplemental products for Warren County. In that check, KBWG came from NOAA Aviation Weather Center and the separate NWS alerts request returned HTTP 403.

## Phase 4 presentation results

Twenty-six automated tests passed on Linux x86-64. The Phase 4 cases covered loopback OBS output, explicit approval and revocation, exact NWS text, exercise isolation, stale and missing product suppression, durable speech claims, operator mute, and regional basemap coverage. Earlier phase and shared contract checks passed.

Chromium verified the local map at desktop and mobile widths, plus OBS refresh after approval and revocation. A connected NOAA check retrieved a timestamped transparent PNG. eSpeak NG synthesized a 22.05 kHz mono WAV from synthetic text. The tests exercised process termination on mute with a controlled playback process. Physical speaker playback and capture in OBS Studio were outside this test environment.

## Phase 5 recovery results

Thirty-two automated tests passed on Linux x86-64 with Python 3.12.16. Phase 5 tests covered byte-limited pagination, resumed delivery, mismatched restore cursors, two-county live query scope, backup with an uncommitted writer, failed and existing destinations, restore of speech claims with presentation disabled, and a simulated 24-hour outage and recovery with a duplicate replay. The shared contract checks also passed.

The ARESemcommBot exercise inbox received nine events from two backfill pages. Reimporting those pages reported nine duplicates and zero additional events. Both systemd unit templates passed `systemd-analyze verify` with the test workspace and interpreter paths. The live 24-hour soak and NOAA Weather Radio hardware test remain open.

## Project-specific gates
- Inject HTTP timeout, malformed JSON, 429/5xx and no network: preserve prior cache, show stale age, back off, and recover.
- Replay alert revision and cancel followed by an older update; never resurrect an older warning. Known expiry transitions offline using UTC.
- Ensure test or exercise alert is conspicuously labeled and excluded from live actions. Unknown provider status requires review.
- Verify alert wording, source attribution and geographic filtering against official fixtures; test boundary/unknown geometries.
- Proposed performance target: process valid payload within 5 seconds of retrieval on reference host; polling latency depends on configured interval and source.
- Confirm manual mute, public feed separation, no outbound RF and no claims of official warning authority.

## Common gates

| ID | Test | Required outcome |
|---|---|---|
| C01 | Validate six example events; mutate required field, event type and version | Good fixtures pass, invalid inputs rejected with reason |
| C02 | Import or publish identical event ID three times | One event in persistent store; no repeated side effect |
| C03 | Shut down external source and restart service while offline | Local data retained, stale/degraded state visible, bounded retries |
| C04 | Reconnect and reconcile from backed-up outbox | All committed events available, deduplicated, missing references resolved |
| C05 | Kill process mid-write and reopen storage | No corrupt committed events; partial artifacts quarantined; recovery logged |
| C06 | Load different area ID, county list and time zone | No code changes required; UTC timestamps preserved; config validated |
| C07 | Attempt unauthorized access to restricted data and actions | Access denied and audited; no leakage to public view |
| C08 | Import synthetic exercise and real-like fixtures together | Exercise clearly labeled and excluded from live actions |
| C09 | Fill storage to configured threshold | Degraded health, controlled retention/ingest behavior, no silent loss |
| C10 | Restore a backup to separate clean test environment | Event counts, IDs, evidence links and configuration checked |
| C11 | Run after dependencies/models have been cached with internet blocked | Local functionality continues; network dependencies explicitly stale/offline |
| C12 | Run continuously 24 hours in test mode | Record CPU/RAM, disk growth, backlog, restart count, errors; no unexplained loss |

## Test record template

| Case | Date UTC | Build / host | Fixture or test setup | Observed result | Pass/fail | Evidence / follow-up |
|---|---|---|---|---|---|---|
| C01 | | | | | | |
