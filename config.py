"""Configuration : fichier .env, dossier de données, clé secrète et adresse du serveur.

`python config.py` prépare tout ce qui manque et affiche les adresses (utilisé par run.sh).
"""

import os
import secrets
import socket
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import engine

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"


@dataclass(frozen=True)
class Config:
    admin_pin: str
    port: int
    base_url: str
    data_dir: Path
    missions_file: Path
    test_mode: bool = False

    @property
    def db_path(self):
        return self.data_dir / "killer.db"

    @property
    def secret_key(self):
        return (self.data_dir / "secret_key").read_text()


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                values[key.strip()] = value.strip().strip("\"'")
    return values


def local_ip():
    """Adresse de l'interface qui porte la route par défaut, ou None.

    connect() en UDP n'envoie aucun paquet : le noyau choisit seulement une interface.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return None


def load():
    """Lit la configuration. Une variable d'environnement l'emporte sur .env."""
    env = {**read_env(ENV_FILE), **os.environ}
    test_mode = env.get("KILLER_TEST") == "1"

    pin = env.get("ADMIN_PIN", "")
    if not (pin.isascii() and pin.isdigit() and len(pin) >= 4):
        sys.exit("ADMIN_PIN doit contenir au moins 4 chiffres dans .env. Lance ./run.sh.")
    try:
        port = int(env.get("PORT") or 8000) + (1 if test_mode else 0)
    except ValueError:
        sys.exit("PORT doit être un nombre dans .env.")

    base_url = env.get("BASE_URL", "").rstrip("/")
    if not base_url:
        base_url = f"http://{local_ip() or '127.0.0.1'}:{port}"
    elif test_mode:  # même machine, mais jamais le port de la vraie partie
        base_url = f"http://{urlsplit(base_url).hostname}:{port}"

    return Config(
        admin_pin=pin,
        port=port,
        base_url=base_url,
        data_dir=ROOT / ("data-test" if test_mode else "data"),
        missions_file=ROOT / ("scripts/missions-test.txt" if test_mode else "missions.txt"),
        test_mode=test_mode,
    )


def prepare_env():
    """Crée .env et le code PIN s'ils manquent. Renvoie le PIN s'il vient d'être généré."""
    if not ENV_FILE.exists():
        ENV_FILE.write_text((ROOT / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
        ENV_FILE.chmod(0o600)
    if read_env(ENV_FILE).get("ADMIN_PIN") or os.environ.get("ADMIN_PIN"):
        return None
    pin = f"{secrets.randbelow(10**6):06d}"
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if line.partition("=")[0].strip() != "ADMIN_PIN"]
    ENV_FILE.write_text("\n".join([*lines, f"ADMIN_PIN={pin}", ""]), encoding="utf-8")
    return pin


def prepare_data(config):
    """Crée le dossier de données, la clé secrète et la base, sans rien écraser."""
    config.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_file = config.data_dir / "secret_key"
    if not key_file.exists():
        key_file.touch(mode=0o600)
        key_file.write_text(secrets.token_hex(32))
    conn = engine.connect(config.db_path)
    engine.init_db(conn)
    conn.close()


def main():
    new_pin = prepare_env()
    config = load()
    prepare_data(config)
    print()
    print("  KILLER" + ("  (mode test, base séparée)" if config.test_mode else ""))
    print(f"  Joueurs : {config.base_url}/")
    print(f"  Hub     : {config.base_url}/hub")
    print(f"  Admin   : {config.base_url}/admin")
    if new_pin:
        print(f"  Code PIN de l'admin : {new_pin}  (généré, enregistré dans .env)")
    else:
        print("  Code PIN de l'admin : voir ADMIN_PIN dans .env")
    if urlsplit(config.base_url).hostname == "127.0.0.1":
        print("  ATTENTION : aucun réseau détecté, les téléphones ne pourront pas se connecter.")
    print("  Si l'adresse est fausse (Docker, VPN), fixe BASE_URL dans .env.")
    print()


if __name__ == "__main__":
    main()
