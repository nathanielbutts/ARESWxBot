cd ~/bin/ARESWxBot
source .venv/bin/activate
export PYTHONPATH="$PWD/src"
python -m ares_wxbot --config config.local.yaml dashboard
