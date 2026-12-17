# Offline lifecycle scenarios

[lifecycle-scenarios.json](lifecycle-scenarios.json) specifies ordered inputs and expected outcomes for the mocked collector. Start each scenario with empty state and an injected UTC clock. The revision labels are symbolic. Generate representative provider payloads and wire the scenarios into the Phase 1 replay test. Every scenario is exercise-only.

The existing [shared examples](../../shared/examples/) cover wire compatibility across all bots. They include one alert and one health event, so they cannot demonstrate revision ordering, expiry or source recovery on their own.
