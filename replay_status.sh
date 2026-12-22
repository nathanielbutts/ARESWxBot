#!/bin/bash

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export PYTHONPATH=src

mkdir -p data
run_dir=$(mktemp -d data/outage.XXXXXX)

python -m ares_wxbot --db "$run_dir/events.sqlite3" replay tests/fixtures/expiry-during-outage.json &&
python -m ares_wxbot --db "$run_dir/events.sqlite3" status --at 2026-12-16T19:17:00Z
python -m ares_wxbot events
