# ARESWxBot — Phased roadmap

The Phase 0 baseline is in place. Phase 1 includes the offline collector, an opt-in NWS poller, and bounded recent-history reconciliation. Simulated HTTP and offline replay gates passed. A successful poll against the real endpoint remains to be verified. Phase 2 adds the local dashboard. Phase 3 adds opt-in radar, station observations, the SPC Day 1 outlook, and USGS river observations. Phase 4 adds a bundled radar basemap, approved presentation and optional local speech. Phase 5 begins with recovery tools, multi-county verification and optional deployment units. See the [design review](PHASE_0.md) and [acceptance results](ACCEPTANCE_CRITERIA.md). Dates and effort are intentionally uncommitted until equipment and resource availability are known. Every phase ends with a testable gate and updated documentation. A failure stops the release and is investigated before progression.

| Phase | Milestone | Deliverables | Exit gate |
|---|---|---|---|
| 0 | Contract & fixture harness | Shared schema, YAML configuration, mocked alert lifecycle and health model | All six common fixtures validate; replay runs with network blocked. |
| 1 | Official alert ingestion | Single NWS adapter, polling, storage, dedup, lifecycle; CLI or simple API | Replay issue/update/cancel/expiry and out-of-order events; exactly one record per provider revision; stale banner within configured timeout. |
| 2 | Local weather dashboard | County filter, warning list, timestamps, geometry, source health | Test warning intersecting county plus missing polygon; no false all-clear on timeout; expired alert not active; accessible text equivalent. |
| 3 | Radar and observations | Timestamped radar, SPC and water data, units/quality; station adapter | Old imagery visibly stale; unavailable data stays unknown; fixture unit conversions verified. |
| 4 | Audio and presentation | TTS, approved public view, local OBS source | Exercise cannot enter live stream; official wording unchanged; repeated revision spoken once; operator mute works. |
| 5 | Resilience & expansion | Weather radio, additional configured counties, outbox/backfill, deployment | 24-hour unattended fixture/field soak, outage and restart recover without duplicate notifications; backup restore demonstrated. |

## Phase 1 verification
Run the [local example](../README.md#run-a-local-exercise) to check replay. Use [one live poll](../README.md#poll-nws-for-warren-county) to verify connectivity and the configured county and public zone filters.

## Phase 2 verification

Use the [dashboard exercise](../README.md#open-the-local-weather-dashboard) to inspect a polygon-based warning and an advisory with county codes. The [acceptance results](ACCEPTANCE_CRITERIA.md) cover county scope, missing geometry, expiry and stale-feed presentation.

## Phase 3 verification

Use the [live product switches](../README.md#enable-radar-and-observations) to run one product cycle for Warren County. See the [acceptance results](ACCEPTANCE_CRITERIA.md) for unit conversion, cached imagery, validity windows and stale-feed behavior.

## Phase 4 verification

Review the [local approval workflow](../README.md#approve-live-alerts-for-obs-or-local-speech), then test approval, revocation and local mute. Confirm the offline basemap still shows the county and regional reference features when the radar frame is unavailable.

## Phase 5 verification

The first slice covers checked backup and restore, resumable offline outbox delivery, multi-county scope, and optional user services. Fixture tests include outage, restart and an accelerated 24-hour exercise. Follow the [deployment guide](../deploy/README.md) for the unattended field run. NOAA Weather Radio reception and field soak remain open.

## Definition of done
- Demonstrate milestone tests; record platform, versions, fixture data and actual outcomes.
- Feature flags default safe/off; tests and documentation updated; version tagged and rollback documented.
- No production deployment until outage exercises, backup restore, access controls and operational owner approval.
- Integration readiness: schema checksum matches sibling repos, producer/consumer fixture exchange passes and offline backfill is verified.
