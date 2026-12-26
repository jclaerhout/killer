#!/usr/bin/env python3
"""Faux joueurs pour essayer l'app seul, contre le serveur lancé par ./run.sh --test.

    .venv/bin/python scripts/bots.py 6             # 6 bots qui confirment leur mort
    .venv/bin/python scripts/bots.py 6 --attaque   # ils déclarent aussi des meurtres

Les bots passent par les mêmes pages que les téléphones. Ils refusent de jouer sur la
vraie partie.
"""

import argparse
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

NAMES = ["Agathe", "Basile", "Capucine", "Désiré", "Élodie", "Fabrice", "Gaëlle", "Hector",
         "Inès", "Jules", "Katia", "Léon", "Margot", "Nestor", "Odile", "Prosper"]


class Bot:
    def __init__(self, url, name):
        self.url, self.name = url, name
        self.http = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )

    def page(self, path="/", **form):
        """GET, ou POST s'il y a un formulaire. Renvoie la page, redirection suivie."""
        data = urllib.parse.urlencode(form).encode() if form else None
        with self.http.open(self.url + path, data, timeout=5) as response:
            return response.read().decode()

    def play(self, confirm_after, attack):
        """Un tour : regarde l'écran, et appuie sur un bouton s'il y a lieu."""
        html = self.page()
        if kill_id := self.button(html, "/kill/confirm", "kill_id"):
            time.sleep(confirm_after)
            self.page("/kill/confirm", kill_id=kill_id)
            print(f"{self.name} confirme sa mort.")
        elif attack and random.random() < 0.05:
            if target_id := self.button(html, "/kill/declare", "target_id"):
                self.page("/kill/declare", target_id=target_id)
                print("Un bot déclare un meurtre.")

    @staticmethod
    def button(html, action, field):
        form = re.search(rf'action="{action}".*?name="{field}" value="(\d+)"', html, re.S)
        return form.group(1) if form else None


def main():
    parser = argparse.ArgumentParser(description="Faux joueurs pour le mode test.")
    parser.add_argument("nombre", type=int, nargs="?", default=6, help="de 1 à 16 (6 par défaut)")
    parser.add_argument("--attaque", action="store_true", help="les bots tuent aussi")
    parser.add_argument("--delai", type=float, default=2, help="secondes avant de confirmer sa mort")
    parser.add_argument("--url", default="http://127.0.0.1:8001", help="serveur de test")
    args = parser.parse_args()
    if not 1 <= args.nombre <= len(NAMES):
        parser.error(f"entre 1 et {len(NAMES)} bots")

    url = args.url.rstrip("/")
    try:
        if 'name="killer-mode" content="test"' not in Bot(url, "").page():
            sys.exit("Ce serveur héberge la vraie partie. Lance ./run.sh --test à la place.")
    except OSError:
        sys.exit(f"Aucun serveur sur {url}. Lance d'abord ./run.sh --test.")

    bots = [Bot(url, name) for name in NAMES[: args.nombre]]
    for bot in bots:
        joined = "Tu es inscrit" in bot.page("/join", name=bot.name)
        print(f"{bot.name} {'rejoint le lobby' if joined else 'ne peut pas entrer'}.")
    print("Les bots jouent. Démarre la partie dans /admin. Ctrl+C pour les arrêter.")

    while True:
        for bot in bots:
            try:
                bot.play(args.delai, args.attaque)
            except OSError:
                print("Le serveur ne répond pas, nouvel essai...")
                break
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
