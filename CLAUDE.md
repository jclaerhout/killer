# Killer digital

Petite application web pour jouer au « killer » pendant une soirée (environ 12 joueurs,
smartphones sur le Wi-Fi local, un iPad comme écran commun). Le cahier des charges complet
est dans `PROMPT.md` ; les choix faits en route sont dans la section « Décisions » du README.

## Règle absolue : ne jamais révéler les secrets d'une partie

L'organisateur joue aussi. Pendant une partie, ni l'admin, ni le hub, ni les logs, ni le
terminal ne doivent montrer un tueur, une cible ou une mission non accomplie.

- Ne lis jamais `data/killer.db` et n'affiche jamais son contenu.
- La table `events` (journal de la partie) contient tous les secrets : elle ne sort que par
  `engine.recap` et les résultats, une fois la partie terminée.
- N'affiche pas le contenu de `missions.txt` dans le terminal ni dans un résumé.
- Pour essayer ou déboguer, utilise `./run.sh --test` : base, port, cookies et missions séparés.
- Un message d'erreur ou de log ne contient ni cible, ni tueur, ni mission, ni jeton.

## Stack

Python du système dans `.venv`, Flask, Gunicorn (1 worker, 8 threads), SQLite sans ORM,
Jinja2, HTMX copié dans `static/`, un seul fichier CSS. Pas d'étape de build, pas de CDN :
tout doit marcher sans Internet. Le hub tourne sur une télé Samsung de 2021 (Chromium 76) : pas de
syntaxe JS ou CSS plus récente dans ce qu'il charge.

## Où est quoi

- `engine.py` : règles, transactions, invariant, et les « vues » qui décident ce que chaque
  écran a le droit de voir. Ne dépend pas de Flask.
- `app.py` : routes, cookies, polling (204 si rien n'a changé).
- `config.py` : `.env`, clé secrète, détection de l'IP.
- `templates/_*.html` : fragments rechargés par le polling.

## Commandes

    ./run.sh                        # la vraie partie
    ./run.sh --test                 # serveur d'essai
    .venv/bin/python scripts/bots.py 6
    .venv/bin/python -m pytest -q
