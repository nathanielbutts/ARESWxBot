# Offline lifecycle scenarios

[lifecycle-scenarios.json](lifecycle-scenarios.json) records the Phase 0 scenario expectations. The executable replays are `cancel-and-late-update.json`, `expiry-during-outage.json`, and `exercise-and-unknown-status.json`. Use a separate exercise database for each.

A replay is a JSON array of steps ordered by ISO timestamps in `at`. A `poll` step supplies a complete GeoJSON FeatureCollection in `snapshot`. A `failure` step supplies simulated diagnostics in `detail`. A `tick` advances the clock while preserving the previous poll result. The CLI keeps the last success and alert state in SQLite between commands.

The existing [shared examples](../../shared/examples/) cover wire compatibility. Real-looking input in this harness remains exercise data.

Use `dashboard-preview.json` for an exercise dashboard with a polygon-based warning and a county-coded advisory without a polygon.
