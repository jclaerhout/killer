#!/usr/bin/env bash
# Lance le killer : ./run.sh (vraie partie) ou ./run.sh --test (serveur d'essai).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

case "${1:-}" in
  "") ;;
  --test) export KILLER_TEST=1 ;;
  *) echo "Usage : ./run.sh [--test]" >&2; exit 2 ;;
esac

PY=.venv/bin/python

# 1. Le venv. Ubuntu livre ensurepip à part (paquet python3-venv) ; s'il manque mais que
#    pip est installé sur le système, on s'en sert pour remplir un venv sans pip.
if [ ! -x "$PY" ]; then
  echo "Création du venv..."
  if python3 -c 'import ensurepip' 2>/dev/null; then
    python3 -m venv .venv
  elif python3 -m pip --version >/dev/null 2>&1; then
    python3 -m venv --without-pip .venv
  else
    echo "Il manque de quoi créer un venv. Lance : sudo apt install python3-venv" >&2
    exit 1
  fi
fi

# 2. Les dépendances, seulement si requirements.txt a changé : ensuite, plus besoin d'Internet.
if ! cmp -s requirements.txt .venv/requirements.installed; then
  echo "Installation des dépendances (Internet nécessaire)..."
  if "$PY" -m pip --version >/dev/null 2>&1; then
    "$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt
  else
    python3 -m pip --python "$PY" install --quiet --disable-pip-version-check -r requirements.txt
  fi
  cp requirements.txt .venv/requirements.installed
fi

# 3. .env, code PIN, clé secrète, base de données, puis affichage des adresses.
"$PY" config.py

# 4. Le serveur, en empêchant la mise en veille tant qu'il tourne.
INHIBIT=(systemd-inhibit --what=sleep:idle:handle-lid-switch --mode=block
         --who=Killer "--why=Partie de killer en cours")
if "${INHIBIT[@]}" true 2>/dev/null; then
  exec "${INHIBIT[@]}" "$PY" -m gunicorn
fi
echo "ATTENTION : impossible de bloquer la mise en veille. Désactive-la dans les réglages." >&2
exec "$PY" -m gunicorn
