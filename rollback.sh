(cd shared && sha256sum -c SHA256SUMS)
python tests/validate_events.py
PYTHONPATH=src python -m unittest discover -s tests -v
