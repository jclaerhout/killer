"""Couche web du killer : routes, cookies et polling. Les règles sont dans engine.py."""

import base64
import hashlib
import hmac
import sqlite3
import threading
import time
from functools import wraps
from pathlib import Path

import segno
from flask import (
    Blueprint, Flask, current_app, g, make_response, redirect, render_template, request, session,
)
from markupsafe import Markup
from segno.helpers import make_wifi_data
from werkzeug.exceptions import RequestEntityTooLarge

import config as configuration
import engine
from engine import GameError

SESSION_SECONDS = 48 * 3600
STATIC = Path(__file__).parent / "static"
RECAP_FONT = STATIC / "abril-fatface.woff2"
# Le récit est autonome : ses styles et ses images sont dans la page, et rien ne s'y exécute.
RECAP_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
    "frame-ancestors 'none'; form-action 'none'; base-uri 'none'"
)
PIN_ATTEMPTS = 5
PIN_WINDOW = 5 * 60  # secondes

bp = Blueprint("killer", __name__)


def create_app(config=None):
    config = config or configuration.load()
    configuration.prepare_data(config)

    app = Flask(__name__)
    # Le PIN entre dans la clé : le changer déconnecte tous les admins.
    app.secret_key = config.secret_key + config.admin_pin
    # Les cookies ne dépendent pas du port : sans suffixe, le mode test et la vraie
    # partie se voleraient leurs sessions.
    suffix = "_test" if config.test_mode else ""
    app.config.update(
        KILLER=config,
        PLAYER_COOKIE="killer_player" + suffix,
        PIN_FAILURES={},
        PIN_LOCK=threading.Lock(),
        SESSION_COOKIE_NAME="killer_admin" + suffix,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=SESSION_SECONDS,
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    app.logger.setLevel("INFO")
    # Par défaut Flask écrit le chemin demandé, donc un éventuel jeton /r/<jeton>.
    app.log_exception = lambda exc_info: app.logger.error(
        "erreur imprévue dans %s", request.endpoint, exc_info=exc_info
    )
    app.register_blueprint(bp)
    app.add_template_filter(clock)
    app.add_template_filter(french)
    app.add_template_filter(day)
    app.add_template_filter(duration)
    app.add_template_filter(lambda data: base64.b64encode(data).decode(), "base64")
    # Dans l'adresse des fichiers : une télé ne peut pas garder l'ancien style en mémoire.
    files = b"".join((STATIC / name).read_bytes() for name in ("style.css", "app.js", "sound.js", "htmx.min.js"))
    version = hashlib.sha256(files).hexdigest()[:8]
    app.context_processor(lambda: {"test_mode": config.test_mode, "static_version": version})
    app.teardown_appcontext(close_db)
    app.after_request(set_headers)
    app.register_error_handler(404, lambda e: (message_page("Cette page n'existe pas."), 404))
    app.register_error_handler(
        500, lambda e: (message_page("Petit souci technique. Recharge la page."), 500)
    )
    return app


# --- Outils ----------------------------------------------------------------------


def db():
    """Une connexion SQLite par requête, fermée à la fin par close_db."""
    if "db" not in g:
        g.db = engine.connect(current_app.config["KILLER"].db_path)
    return g.db


def close_db(_error):
    if "db" in g:
        g.pop("db").close()


def set_headers(response):
    # Les fichiers statiques et les photos fixent leur propre règle de cache.
    response.headers.setdefault("Cache-Control", "no-store")
    # Le navigateur lui-même refuse tout ce qui viendrait d'ailleurs que de ce serveur.
    # blob: sert à lire la photo choisie sur le téléphone, avant de la recadrer.
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
    )
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def clock(timestamp):
    return time.strftime("%Hh%M", time.localtime(timestamp))


def day(timestamp):
    return time.strftime("%d/%m/%Y", time.localtime(timestamp))


def duration(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    return f"{hours}\u00a0h\u00a0{minutes:02d}" if hours else f"{minutes}\u00a0min"


def french(text):
    """Espaces insécables : un guillemet ou un « ? » ne reste jamais seul en bout de ligne."""
    text = text.replace("« ", "«\u00a0")
    for sign in "»?!:;":
        text = text.replace(f" {sign}", f"\u00a0{sign}")
    return text


def qr_code(text):
    svg = segno.make(text, error="m", micro=False).svg_inline(
        omitsize=True, border=4, dark="#1a0a10", light="#fff6ee"
    )
    return Markup(svg)


def form_id(name):
    """Identifiant reçu d'un formulaire. -1 ne correspond jamais à rien."""
    value = request.form.get(name, -1, type=int)
    return value if 0 < value < 2**63 else -1  # au-delà, SQLite lèverait une erreur


def message_page(message):
    return render_template("message.html", message=message)


# --- Polling -----------------------------------------------------------------------


def fragment(name, view, message=None):
    """Le contenu vivant d'un écran, avec son empreinte.

    Le navigateur renvoie l'empreinte à chaque appel ; poll() répond 204 tant qu'elle
    est la même. Le message n'en fait pas partie : il reste affiché jusqu'au prochain
    vrai changement.
    """
    content = render_template(f"_{name}.html", **view)
    fingerprint = hashlib.sha256(content.encode()).hexdigest()[:16]
    html = render_template(
        "_screen.html",
        content=Markup(content),
        fingerprint=fingerprint,
        poll_url=f"/{name}/poll",
        message=message,
    )
    return Markup(html), fingerprint


def page(name, view):
    html, _ = fragment(name, view)
    return render_template("page.html", name=name, screen=html)


def poll(name, view):
    html, fingerprint = fragment(name, view)
    if request.args.get("fp") == fingerprint:
        return "", 204
    return html


def run_action(action):
    """Exécute une action du moteur. Renvoie le message à afficher si elle est refusée."""
    try:
        action()
    except GameError as error:
        current_app.logger.info("%s : refusé (%s)", request.endpoint, error)
        return str(error)
    except (engine.InvariantError, sqlite3.Error, OSError):  # OSError : récit impossible à écrire
        current_app.logger.exception("%s : annulé, rien n'a été enregistré", request.endpoint)
        return "Petit souci technique, rien n'a été enregistré. Réessaie."
    current_app.logger.info("%s : ok", request.endpoint)
    return None


def after_action(name, view, message):
    """HTMX reçoit l'écran à jour ; un formulaire classique est redirigé."""
    if "HX-Request" in request.headers:
        return make_response(fragment(name, view, message)[0])
    return redirect("/" if name == "player" else f"/{name}", 303)


# --- Joueur --------------------------------------------------------------------------


def session_token():
    return request.cookies.get(current_app.config["PLAYER_COOKIE"])


def set_session_token(response, token):
    response.set_cookie(
        current_app.config["PLAYER_COOKIE"],
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="Lax",
    )
    return response


def run_as_player(action):
    """action reçoit l'identifiant du joueur, tiré de son cookie et de rien d'autre."""

    def with_player():
        me = engine.player_id_from_session(db(), session_token())
        if me is None:
            raise GameError("Tu n'es plus connecté à la partie sur ce téléphone.")
        action(me)

    return run_action(with_player)


def player_action(action):
    message = run_as_player(action)
    return after_action("player", engine.player_view(db(), session_token()), message)


@bp.get("/")
def player_page():
    return page("player", engine.player_view(db(), session_token()))


@bp.get("/player/poll")
def player_poll():
    return poll("player", engine.player_view(db(), session_token()))


@bp.post("/join")
def join():
    token = session_token()

    def register():
        nonlocal token
        if engine.player_id_from_session(db(), token) is not None:
            raise GameError("Tu es déjà inscrit sur ce téléphone.")
        token = engine.join(db(), request.form.get("name", ""))

    message = run_action(register)
    response = after_action("player", engine.player_view(db(), token), message)
    return response if message else set_session_token(response, token)


@bp.post("/kill/declare")
def declare_kill():
    return player_action(lambda me: engine.declare_kill(db(), me, form_id("target_id")))


@bp.post("/kill/cancel")
def cancel_kill():
    return player_action(lambda me: engine.cancel_kill(db(), form_id("kill_id"), me))


@bp.post("/kill/confirm")
def confirm_kill():
    return player_action(lambda me: engine.confirm_kill(db(), form_id("kill_id"), me))


@bp.post("/kill/contest")
def contest_kill():
    return player_action(lambda me: engine.contest_kill(db(), form_id("kill_id"), me))


@bp.post("/photo")
def set_photo():
    """Appelée par app.js, qui envoie le JPEG brut et affiche le texte en cas de refus."""
    request.max_content_length = engine.PHOTO_MAX
    try:
        jpeg = request.get_data()
    except RequestEntityTooLarge:
        return "Cette photo est trop lourde.", 413, {"Content-Type": "text/plain; charset=utf-8"}
    message = run_as_player(lambda me: engine.set_photo(db(), me, jpeg))
    if message:
        return message, 400, {"Content-Type": "text/plain; charset=utf-8"}
    return "", 204


@bp.get("/photo/<token>")
def photo(token):
    jpeg = engine.photo(db(), token)
    if jpeg is None:
        return "", 404
    return jpeg, {"Content-Type": "image/jpeg",
                  "Cache-Control": "private, max-age=31536000, immutable"}


@bp.route("/r/<token>", methods=["GET", "POST"])
def reconnect(token):
    """Le GET ne consomme rien : l'aperçu d'un lien dans une messagerie ne doit pas le griller."""
    if request.method == "GET":
        name = engine.reconnect_name(db(), token)
        if name is None:
            return message_page("Ce lien a déjà servi ou n'est plus valable."), 410
        return render_template(
            "reconnect.html", name=name, url=request.path, photos=engine.photos_of(db(), [name])
        )
    try:
        session_token = engine.use_reconnect(db(), token)
    except GameError as error:
        return message_page(str(error)), 410
    current_app.logger.info("%s : ok", request.endpoint)
    return set_session_token(redirect("/", 303), session_token)


# --- Hub ------------------------------------------------------------------------------


def hub_view():
    config = current_app.config["KILLER"]
    url = config.base_url + "/"
    # Le texte que l'appareil photo d'un téléphone comprend comme « rejoindre ce Wi-Fi ».
    join_wifi = make_wifi_data(
        config.wifi_name, config.wifi_password or None, "WPA" if config.wifi_password else None
    )
    wifi = {"name": config.wifi_name, "password": config.wifi_password, "qr": qr_code(join_wifi)}
    return {**engine.hub_view(db()), "url": url, "qr": qr_code(url), "wifi": wifi}


@bp.get("/hub")
def hub_page():
    return page("hub", hub_view())


@bp.get("/hub/poll")
def hub_poll():
    return poll("hub", hub_view())


# --- Récit de la partie ------------------------------------------------------------------


def recap_name(recap):
    started = time.localtime(recap["results"]["started_at"])
    return time.strftime("killer-%Y-%m-%d-%Hh%Mm%S.html", started)


def render_recap(recap):
    return render_template("recap.html", font=RECAP_FONT.read_bytes(), **recap)


def save_recap(recap):
    """Garde le récit dans data/recaps/ avant que la partie soit effacée de la base.

    Pas avant : tant que la fin peut être annulée, ce fichier trahirait une partie en cours.
    """
    folder = current_app.config["KILLER"].data_dir / "recaps"
    folder.mkdir(mode=0o700, exist_ok=True)
    draft = folder / "recap.tmp"
    draft.write_text(render_recap(recap), encoding="utf-8")
    draft.replace(folder / recap_name(recap))


@bp.get("/recap")
def recap():
    try:
        story = engine.recap(db())
    except GameError as error:
        return message_page(str(error)), 403
    headers = {"Content-Security-Policy": RECAP_CSP}
    if "download" in request.args:
        headers["Content-Disposition"] = f'attachment; filename="{recap_name(story)}"'
    return render_recap(story), headers


# --- Admin -----------------------------------------------------------------------------


def admin_only(route):
    @wraps(route)
    def guarded():
        if session.get("admin"):
            return route()
        if "HX-Request" in request.headers:
            return "", 401, {"HX-Redirect": "/admin"}
        return redirect("/admin", 303)

    return guarded


def admin_view():
    config = current_app.config["KILLER"]
    view = engine.admin_view(db())
    try:
        view["mission_count"] = sum(map(len, engine.load_missions(config.missions_file)))
    except GameError:
        view["mission_count"] = 0
    for player in view["players"]:
        if token := player.pop("reconnect_token"):
            player["link"] = f"{config.base_url}/r/{token}"
            player["qr"] = qr_code(player["link"])
    return view


def admin_action(action):
    message = run_action(action)
    return after_action("admin", admin_view(), message)


def pin_is_right(pin):
    """Vérifie le code en limitant les essais ratés par adresse IP. None : trop d'essais."""
    failures = current_app.config["PIN_FAILURES"]
    ip, now = request.remote_addr, time.monotonic()
    with current_app.config["PIN_LOCK"]:
        recent = [t for t in failures.get(ip, []) if now - t < PIN_WINDOW]
        if len(recent) >= PIN_ATTEMPTS:
            return None
        if hmac.compare_digest(pin.encode(), current_app.config["KILLER"].admin_pin.encode()):
            failures.pop(ip, None)
            return True
        failures[ip] = [*recent, now]
        return False


@bp.get("/admin")
def admin_page():
    if not session.get("admin"):
        return render_template("login.html", error=None)
    return page("admin", admin_view())


@bp.post("/admin/login")
def admin_login():
    right = pin_is_right(request.form.get("pin", ""))
    if right:
        session.permanent = True
        session["admin"] = True
        return redirect("/admin", 303)
    current_app.logger.warning("code PIN refusé pour %s", request.remote_addr)
    if right is None:
        return render_template("login.html", error="Trop d'essais. Attends cinq minutes."), 429
    return render_template("login.html", error="Mauvais code."), 403


@bp.get("/admin/poll")
@admin_only
def admin_poll():
    return poll("admin", admin_view())


@bp.post("/admin/start")
@admin_only
def admin_start():
    path = current_app.config["KILLER"].missions_file

    def start():
        priority, others = engine.load_missions(path)
        engine.start_game(db(), others, priority=priority)

    return admin_action(start)


@bp.post("/admin/kick")
@admin_only
def admin_kick():
    return admin_action(lambda: engine.kick_from_lobby(db(), form_id("player_id")))


@bp.post("/admin/clear")
@admin_only
def admin_clear():
    return admin_action(lambda: engine.clear_lobby(db()))


@bp.post("/admin/remove")
@admin_only
def admin_remove():
    return admin_action(lambda: engine.remove_player(db(), form_id("player_id")))


@bp.post("/admin/kill/confirm")
@admin_only
def admin_confirm_kill():
    return admin_action(lambda: engine.confirm_kill(db(), form_id("kill_id")))


@bp.post("/admin/kill/cancel")
@admin_only
def admin_cancel_kill():
    return admin_action(lambda: engine.cancel_kill(db(), form_id("kill_id")))


@bp.post("/admin/undo")
@admin_only
def admin_undo():
    return admin_action(lambda: engine.undo_last(db(), form_id("snapshot_id")))


@bp.post("/admin/reconnect")
@admin_only
def admin_reconnect():
    return admin_action(lambda: engine.create_reconnect(db(), form_id("player_id")))


@bp.post("/admin/reconnect/close")
@admin_only
def admin_reconnect_close():
    return admin_action(lambda: engine.close_reconnect(db(), form_id("player_id")))


@bp.post("/admin/end")
@admin_only
def admin_end():
    return admin_action(lambda: engine.end_game(db()))


@bp.post("/admin/new")
@admin_only
def admin_new():
    keep = request.form.get("keep") == "1"
    return admin_action(lambda: engine.new_game(db(), keep, archive=save_recap))
