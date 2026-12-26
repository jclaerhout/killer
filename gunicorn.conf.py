"""Réglages de Gunicorn, lus automatiquement quand on le lance depuis ce dossier."""

import config

wsgi_app = "app:create_app()"
bind = f"0.0.0.0:{config.load().port}"

workers = 1  # un seul processus : l'état est dans SQLite, les essais de PIN en mémoire
worker_class = "gthread"
threads = 8
keepalive = 5  # un peu plus que l'intervalle de polling, pour réutiliser les connexions
graceful_timeout = 5

# Pas de journal d'accès : on y lirait les jetons de reconnexion, et l'heure à laquelle
# chaque téléphone déclare un meurtre.
accesslog = None
control_socket_disable = True
