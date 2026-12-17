# Phase 0 design review

## Repository baseline

ARESWxBot targets a standalone Linux installation with a portable area configuration. The sample profile uses Warren County, Kentucky, FIPS 21227, and America/Chicago for display. The starting baseline is Python 3.11 or later, a fixture-driven local CLI, a single SQLite writer, and UTC timestamps. Linux Mint desktop is the provisional reference host. Raspberry Pi performance needs measurement. The example defaults to exercise mode with live fetching, MQTT, TTS and public output disabled.

The shared v1.0.0 directory comes from the starter archive. Its exact schema version and strict fields require coordinated changes across the three bots. Keep delivery and provider deduplication distinct. The wire event ID identifies a committed event across retries. Provider identity determines which CAP message and alert revision were received. Keep the original payload linked to its normalized event and store current alert state as a separate projection. The producer contract calls for committing each event and its pending outbox entry together. MQTT transport is a later milestone.

## Decisions for the first slice

| Topic | Phase 0 design | Open decision or evidence needed |
| --- | --- | --- |
| NWS acquisition | Use a mocked adapter with a configurable feed and injected time. Treat an active feed as a snapshot, with explicit provider messages establishing cancellations. Use the example's 60-second poll and 300-second stale threshold for fixture tests. | Verify geographic query completeness, pagination and refresh behavior. Choose the bounded recent-history reconciliation window and backoff. Capture representative issue, update and cancel payloads before enabling live fetch. |
| Provider identity and ordering | Deduplicate versions using provider identity and a deterministic content fingerprint. Resolve CAP reference chains before projecting alert state. Use provider timestamps and reference ordering, never receipt order alone. Retain unresolved references and terminal state across restart. | Establish the exact provider identity tuple and fingerprint inputs from CAP fixtures. Decide how to quarantine same-identity conflicts, ambiguous chains and updates without a resolvable predecessor. |
| Alert lifecycle | Apply an explicit cancel to its referenced alert. Use a known provider expiry with an injected UTC clock. Persist terminal decisions so old revisions cannot reopen the chain. Keep an alert with missing expiry visible for review until its state can be reconciled. | Confirm how to project CAP expiry versus hazard end time. Decide whether offline expiry produces a wire event or only changes derived state. A wire expiry needs an explicit provenance mapping under the existing contract. |
| Geography | Keep FIPS strings as configuration. Evaluate provider county or zone evidence and optional polygons. Preserve alerts with unknown scope for local review. | Confirm the county-to-UGC/SAME/forecast-zone mapping and precedence when codes disagree with geometry. Choose a portable county-boundary source before map work. |
| Health and outage | Track health and data age separately. A valid, complete empty response can refresh source health while leaving the alert lifecycle intact. Failed reads keep the previous cache and last success time. Emit exercise-scoped health for fixture runs. | Specify retry bounds, partial-fetch behavior and recovery when history is incomplete. Confirm operator-facing freshness and latency targets on the reference host. |
| Isolation and storage | Mark fixture events as exercise, unverified and internal. Keep raw provider data local. Separate exercise state from any later live state. Persist deduplication and terminal state through restart. | Determine terminal-state retention relative to backfill, raw payload retention, disk and queue limits, backup cadence, restore drill, owner and access policy before deployment. |
| Contract and release | Keep the supplied event schema and examples byte-for-byte. Treat format, chronology, case routing, geometry bounds and provenance as application concerns where the contract does not enforce them. | Identify a steward for coordinated schema changes and demonstrate cross-repo fixture exchange before integration. Select a license before public release. Confirm repository ownership and visibility before publishing. |

NWS documents an active alert query and a recent historical alert endpoint. Its alert service uses CAP and exposes an index in JSON-LD. This supports investigating a recent-history reconciliation path. A live query and product coverage were outside this review. [NWS API documentation](https://www.weather.gov/documentation/services-web-api) · [NWS Alerts Web Service](https://www.weather.gov/documentation/services-web-alerts)

## Acceptance evidence

| Gate | Evidence |
| --- | --- |
| C01 and shared integrity | Six supplied examples pass, seven invalid mutations are rejected, and all seven schema/example checksums match. The validator was run on Python 3.12 with networking isolated. |
| Offline scenario design | The [synthetic scenarios](../tests/fixtures/lifecycle-scenarios.json) cover deduplication, cancellation, late arrival, expiry, stale state, restart, recovery and exercise isolation. |
| Phase 0 offline replay exit | Pending. Scenario inputs and expected outputs are specified. The replay runner and lifecycle behavior still need execution with networking blocked. |
| Operational acceptance | Pending the applicable release milestones. No live warning data, station hardware, production deployment or GitHub Actions runs were used for acceptance. |

The next implementation slice is a mock adapter with a replay clock and SQLite-backed alert and health state. Validate issue, update, cancel and expiry first, then prove late arrival, duplicate handling and offline restart against the recorded scenarios. This review and scaffold stop before application implementation.
