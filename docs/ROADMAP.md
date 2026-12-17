# ARESWxBot — Phased roadmap

Phase 0 is underway. See the [design review and acceptance evidence](PHASE_0.md). Phases 1 through 5 are pending. Dates and effort are intentionally uncommitted until equipment and resource availability are known. Every phase ends with a testable gate and updated documentation. A failure stops the release and is investigated before progression.

| Phase | Milestone | Deliverables | Exit gate |
|---|---|---|---|
| 0 | Contract & fixture harness | Shared schema, YAML configuration, mocked alert lifecycle and health model | All six common fixtures validate; replay runs with network blocked. |
| 1 | Official alert ingestion | Single NWS adapter, polling, storage, dedup, lifecycle; CLI or simple API | Replay issue/update/cancel/expiry and out-of-order events; exactly one record per provider revision; stale banner within configured timeout. |
| 2 | Local weather dashboard | County filter, warning list, timestamps, geometry, source health | Test warning intersecting county plus missing polygon; no false all-clear on timeout; expired alert not active; accessible text equivalent. |
| 3 | Radar and observations | Timestamped radar, SPC and water data, units/quality; station adapter | Old imagery visibly stale; unavailable data stays unknown; fixture unit conversions verified. |
| 4 | Audio and presentation | TTS, approved public view, local OBS source | Exercise cannot enter live stream; official wording unchanged; repeated revision spoken once; operator mute works. |
| 5 | Resilience & expansion | Weather radio, additional configured counties, outbox/backfill, deployment | 24-hour unattended fixture/field soak, outage and restart recover without duplicate notifications; backup restore demonstrated. |

## First working session
Implement a receive-only, mock-first NWS alert collector with SQLite and an offline replay test for issue/update/cancel/expiry. Do not build radar or streaming yet.

## Definition of done
- Demonstrate milestone tests; record platform, versions, fixture data and actual outcomes.
- Feature flags default safe/off; tests and documentation updated; version tagged and rollback documented.
- No production deployment until outage exercises, backup restore, access controls and operational owner approval.
- Integration readiness: schema checksum matches sibling repos, producer/consumer fixture exchange passes and offline backfill is verified.
