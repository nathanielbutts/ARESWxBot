#!/usr/bin/env python3
"""Offline shared schema smoke tests. No bot runtime or network needed."""
import copy
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

shared = Path(__file__).resolve().parents[1] / "shared"
schema = json.loads((shared / "event.schema.json").read_text())
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())
samples = []
for filepath in sorted((shared / "examples").glob("*.json")):
    sample = json.loads(filepath.read_text())
    validator.validate(sample)
    samples.append(sample)
    print("PASS", filepath.name)
assert len(samples) == 6
for field, value in [("schema_version", "2.0.0"), ("event_id", "bad-id"),
                     ("occurred_at", "yesterday"), ("event_type", "unknown")]:
    invalid = copy.deepcopy(samples[0])
    invalid[field] = value
    assert not validator.is_valid(invalid), field
invalid = copy.deepcopy(samples[0])
del invalid["source"]
assert not validator.is_valid(invalid)
radio = next(s for s in samples if s["event_type"] == "radio.transmission")
invalid = copy.deepcopy(radio)
invalid["payload"]["frequency_hz"] = -1
assert not validator.is_valid(invalid)
invalid = copy.deepcopy(radio)
invalid["source"]["bot"] = "ARESWxBot"
assert not validator.is_valid(invalid)
for line in (shared / "SHA256SUMS").read_text().splitlines():
    digest, filename = line.split("  ", 1)
    assert hashlib.sha256((shared / filename).read_bytes()).hexdigest() == digest, filename
print("PASS 6 positive / 7 negative tests and shared checksums")
