# Shared integration contract — v1.0.0

This identical directory travels with every repository. The schema is the single source of truth for wire structure; the URI is a reserved example identifier, not a network endpoint. Use local files and validation. Examples are fictional exercise data, never live reports.

## Transport and durability
- Each producer writes an immutable event and pending outbox record in one SQLite transaction. Use UUIDs generated once; retain the same ID across retries. Deduplicate provider updates or transmission retries using stable origin IDs and content fingerprints before generating an ID. Provider alert revisions get different event IDs; link prior event via supersedes.
- MQTT topic: `ares/v1/events/<area_id>/<event_type>`, e.g. `ares/v1/events/us-ky-warren/weather.alert`. Use QoS 1, non-retained messages, persistent authenticated subscriptions, ACLs, TLS when crossing hosts. Restrict producer topics by bot. MQTT is optional for standalone deployment: replay JSONL or use a local adapter.
- Persist validated inbox events by event_id in a transaction before acknowledging. QoS 1 is at-least-once; duplicates are normal. Quarantine invalid/newer-major events, record rejection reasons, and never crash the consumer.
- Publisher retries with bounded exponential backoff; broker acknowledgment is not end-to-end delivery. Maintain replay/backfill via authenticated paged export of local events. Consumers detect gaps via reconciliation rather than assume MQTT delivered everything. Keep original events and maintain separate derived state. Order by provider revision/effective time and recorded time; late duplicates cannot reopen canceled/expired alerts.
- Use UTC ISO 8601 with Z; integer frequency Hz; WGS84 GeoJSON longitude, latitude. Area identifies monitoring scope, not necessarily the transmitter or incident location. Use configured county FIPS and polygons; missing geometry is valid. Validate coordinate bounds, chronological constraints and exercise isolation in application logic.

## Authority and safety
- official_source means source authenticated by adapter, not AI interpretation; only verified authoritative feed content gets this status. Radio transcriptions default to unverified. Operator verification requires review of original evidence and an audit record (operator, time, reason).
- Keep raw data private by default; public_approved is a deliberate release decision, not a guarantee of suitability. Use authorization, redaction, human approval and separate public output. Never send welfare details, private contact information, or unreviewed transcripts to public dashboards or cloud inference.
- confidence is optional/null when not calibrated; never use it as proof. is_exercise=true is isolated from live notifications, displays and metrics by default. Weather payload test/exercise status must match exercise routing; unknown is not live until provenance is verified.
- Health events communicate outage/staleness independently of hazard events. No data does not mean no hazard. The system does not issue authoritative warnings, dispatch assistance or replace net control/official channels.

## Versioning
Exact schema 1.0.0 is intentionally strict. Coordinate minor schema changes before deployment (strict consumers may reject extra fields). Major changes require a new topic version, migration and dual-publish test. Share identical schema and examples across repos; check SHA-256 in CI. Unknown event IDs, evidence IDs and supersedes can arrive late; keep pending references and reconcile. For changes to an event, emit a new event rather than mutating the old one.
