# ARESWxBot

**Weather collection, official alert display and automated weather presentation**

Status: Phase 0 repository scaffold (pre-alpha). See the [design review and acceptance evidence](docs/PHASE_0.md).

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

## Getting started

1. Open the `ares-wxbot` repository root. The proposed GitHub repository name is `ares-wxbot`, with private visibility during development.
2. Create a ChatGPT Project with the same name; copy [project instructions](CHATGPT_PROJECT_INSTRUCTIONS.md) into project settings and upload the reference files.
3. Review `config.example.yaml` before connecting actual data sources or hardware.
4. Validate the shared examples locally on Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python tests/validate_events.py
```
Install dependencies while connected or prepare an offline wheelhouse for your platform. Once installed, validation does not require Internet. This command tests the wire schema, not a working bot.
5. Review the [Phase 0 decisions](docs/PHASE_0.md) and [replay scenarios](tests/fixtures/) before implementing the mocked collector.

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
requirements-dev.txt
.gitignore
```

## Operational disclaimer
Experimental ARES support tool, not an official ARRL or NWS product. No affiliation implied. Does not replace official warnings, emergency services or net control. Confirm policy and legal requirements before live monitoring, recording or redistribution. Choose a software license and review dependencies/third-party data terms before publishing. No license has been chosen on your behalf.
