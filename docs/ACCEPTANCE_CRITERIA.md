# ARESWxBot — Acceptance test plan

These are proposed release gates, not completed software tests. Track ID, setup, steps, observed results, pass/fail, evidence, operator and date. Never exercise live emergency notifications without coordination.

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
