"""Moteur du killer : règles, état et vues. Ne dépend pas de Flask.

Tout l'état vit dans SQLite. Chaque action publique ouvre une seule transaction
BEGIN IMMEDIATE, fait ses vérifications à l'intérieur, puis contrôle l'invariant
avant de valider : une action refusée ou boguée ne laisse aucune trace.

Règle de sécurité : les messages d'erreur ne contiennent jamais de cible, de tueur
ou de mission, car ils peuvent finir dans les logs ou sur l'écran de l'organisateur.
"""

import json
import secrets
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from random import SystemRandom

MIN_PLAYERS = 3
NAME_MAX = 20
PHOTO_MAX = 300 * 1024  # octets ; app.js envoie un carré de 512 px, bien plus léger
OPEN = "('pending', 'contested')"  # statuts d'un meurtre encore ouvert

SCHEMA = """
CREATE TABLE IF NOT EXISTS game (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    status     TEXT NOT NULL DEFAULT 'lobby'
               CHECK (status IN ('lobby', 'running', 'finished')),
    started_at REAL,
    ended_at   REAL,
    end_reason TEXT CHECK (end_reason IN ('last', 'manual'))
);
INSERT OR IGNORE INTO game (id) VALUES (1);

CREATE TABLE IF NOT EXISTS missions (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL
);

-- AUTOINCREMENT : un identifiant n'est jamais réutilisé, donc une page périmée
-- ne peut pas agir sur le mauvais joueur, le mauvais meurtre ou le mauvais événement.
CREATE TABLE IF NOT EXISTS players (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    name_key        TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL DEFAULT 'alive'
                    CHECK (status IN ('alive', 'dead', 'removed')),
    target_id       INTEGER REFERENCES players (id),
    mission_id      INTEGER REFERENCES missions (id),
    session_token   TEXT UNIQUE,
    reconnect_token TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS kills (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    killer_id   INTEGER NOT NULL REFERENCES players (id),
    victim_id   INTEGER NOT NULL REFERENCES players (id),
    mission_id  INTEGER NOT NULL REFERENCES missions (id),
    status      TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'contested', 'confirmed', 'cancelled', 'undone')),
    declared_at REAL NOT NULL,
    resolved_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_kill_per_killer
    ON kills (killer_id) WHERE status IN ('pending', 'contested');

CREATE TABLE IF NOT EXISTS snapshots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    label      TEXT NOT NULL,
    kill_id    INTEGER REFERENCES kills (id),
    state      TEXT NOT NULL
);

-- Le journal de la partie, pour le récit de fin. Il contient tous les secrets : seules
-- _results et _recap le lisent, et seulement une fois la partie terminée.
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         REAL NOT NULL,
    kind       TEXT NOT NULL,
    killer_id  INTEGER REFERENCES players (id),
    victim_id  INTEGER REFERENCES players (id),
    mission_id INTEGER REFERENCES missions (id),
    detail     TEXT
);

-- À part de players, pour ne pas charger les images à chaque lecture d'un joueur.
-- Le jeton change avec la photo : son adresse peut rester en cache indéfiniment.
CREATE TABLE IF NOT EXISTS photos (
    player_id INTEGER PRIMARY KEY REFERENCES players (id) ON DELETE CASCADE,
    token     TEXT NOT NULL UNIQUE,
    jpeg      BLOB NOT NULL
);
"""


class GameError(Exception):
    """Action refusée. Le message est en français et peut être affiché tel quel."""


class InvariantError(Exception):
    """L'état obtenu serait incohérent : la transaction est annulée."""


# --- Connexion et transactions ----------------------------------------------


def connect(path):
    # isolation_level=None : pas de transaction implicite, on les ouvre nous-mêmes.
    conn = sqlite3.connect(path, isolation_level=None, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)


@contextmanager
def transaction(conn):
    """Écriture : tout passe, invariant compris, ou rien ne change."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        check_invariant(conn)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@contextmanager
def reading(conn):
    """Lecture : toutes les requêtes du bloc voient le même instant de la partie."""
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.execute("ROLLBACK")


def check_invariant(conn):
    """Les vivants forment une seule boucle fermée, chacun avec une mission unique."""
    open_kills = conn.execute(f"SELECT * FROM kills WHERE status IN {OPEN}").fetchall()
    if _status(conn) != "running":
        if open_kills:
            raise InvariantError("meurtre ouvert alors que la partie n'est pas en cours")
        return

    alive = {p["id"]: p for p in conn.execute("SELECT * FROM players WHERE status = 'alive'")}
    if len(alive) < 2:
        raise InvariantError("partie en cours avec moins de deux vivants")

    missions = {p["mission_id"] for p in alive.values()}
    if None in missions or len(missions) != len(alive):
        raise InvariantError("mission absente ou en double")

    start = current = next(iter(alive))
    for step in range(1, len(alive) + 1):
        current = alive[current]["target_id"]
        if current not in alive:
            raise InvariantError("un vivant cible quelqu'un qui n'est pas en jeu")
        if (current == start) != (step == len(alive)):
            raise InvariantError("les vivants ne forment pas une boucle unique")

    for kill in open_kills:
        killer = alive.get(kill["killer_id"])
        if (
            killer is None
            or killer["target_id"] != kill["victim_id"]
            or killer["mission_id"] != kill["mission_id"]
        ):
            raise InvariantError("meurtre ouvert qui ne correspond plus à la boucle")


# --- Petites aides internes (à appeler dans une transaction) -------------------


def _status(conn):
    return conn.execute("SELECT status FROM game").fetchone()["status"]


def _require(conn, expected):
    status = _status(conn)
    if status != expected:
        raise GameError(
            {
                "lobby": "La partie n'a pas encore commencé.",
                "running": "La partie est déjà en cours.",
                "finished": "La partie est terminée.",
            }[status]
        )


def _log(conn, kind, killer=None, victim=None, mission=None, detail=None):
    """Ajoute une ligne au journal, dans la transaction de l'action qu'elle raconte."""
    conn.execute(
        """INSERT INTO events (at, kind, killer_id, victim_id, mission_id, detail)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (time.time(), kind, killer, victim, mission, detail),
    )


def _log_kill(conn, kind, kill):
    _log(conn, kind, kill["killer_id"], kill["victim_id"], kill["mission_id"])


def _player(conn, player_id):
    return conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()


def _open_kill(conn, kill_id):
    """Le meurtre demandé, à condition qu'il soit encore ouvert."""
    kill = conn.execute("SELECT * FROM kills WHERE id = ?", (kill_id,)).fetchone()
    if kill is None:
        raise GameError("Cette déclaration n'existe pas.")
    if kill["status"] == "confirmed":
        raise GameError("Ce meurtre est déjà confirmé.")
    if kill["status"] in ("cancelled", "undone"):
        raise GameError("Cette déclaration a déjà été annulée.")
    return kill


def _close_kill(conn, kill_id, status):
    conn.execute(
        "UPDATE kills SET status = ?, resolved_at = ? WHERE id = ?",
        (status, time.time(), kill_id),
    )


def _cancel_open_kills(conn, player_id=None):
    """Annule les meurtres ouverts, tous ou seulement ceux qui impliquent un joueur."""
    open_kills = conn.execute(
        f"""SELECT * FROM kills WHERE status IN {OPEN}
              AND (:player IS NULL OR :player IN (killer_id, victim_id)) ORDER BY id""",
        {"player": player_id},
    ).fetchall()
    for kill in open_kills:
        _close_kill(conn, kill["id"], "cancelled")
        _log_kill(conn, "void", kill)


def _leave_loop(conn, player_id, status):
    conn.execute(
        "UPDATE players SET status = ?, target_id = NULL, mission_id = NULL WHERE id = ?",
        (status, player_id),
    )


def _finish(conn, reason):
    _cancel_open_kills(conn)
    conn.execute(
        "UPDATE game SET status = 'finished', ended_at = ?, end_reason = ?",
        (time.time(), reason),
    )
    _log(conn, "end", detail=reason)


def _snapshot(conn, label, kill_id=None, player_id=None):
    """Photographie l'état juste avant un événement, pour pouvoir l'annuler.

    Les jetons de session n'en font pas partie : annuler un meurtre ne doit pas
    déconnecter quelqu'un qui a changé de téléphone entre-temps.
    """
    game = conn.execute("SELECT status, started_at, ended_at, end_reason FROM game").fetchone()
    players = conn.execute("SELECT id, status, target_id, mission_id FROM players")
    state = {"game": dict(game), "players": [dict(p) for p in players], "about": player_id}
    conn.execute(
        "INSERT INTO snapshots (created_at, label, kill_id, state) VALUES (?, ?, ?, ?)",
        (time.time(), label, kill_id, json.dumps(state)),
    )


# --- Lobby et sessions --------------------------------------------------------


def name_key(name):
    """Clé de comparaison : sans accents ni majuscules (Zoé = ZOE)."""
    letters = unicodedata.normalize("NFKD", name)
    return "".join(c for c in letters if not unicodedata.combining(c)).casefold()


def clean_name(raw):
    name = unicodedata.normalize("NFC", " ".join(raw.split()))
    if not name:
        raise GameError("Écris ton prénom pour rejoindre la partie.")
    if len(name) > NAME_MAX:
        raise GameError(f"Ton prénom est trop long ({NAME_MAX} caractères maximum).")
    if not name.isprintable() or not name_key(name):
        raise GameError("Ce prénom contient des caractères que je ne sais pas afficher.")
    return name


def join(conn, raw_name):
    """Inscrit un joueur et renvoie son jeton de session."""
    name = clean_name(raw_name)
    token = secrets.token_urlsafe(32)
    with transaction(conn):
        if _status(conn) != "lobby":
            raise GameError("Trop tard, la partie a déjà commencé.")
        if conn.execute("SELECT 1 FROM players WHERE name_key = ?", (name_key(name),)).fetchone():
            raise GameError("Ce prénom est déjà pris. Ajoute une initiale ou un surnom.")
        conn.execute(
            "INSERT INTO players (name, name_key, session_token) VALUES (?, ?, ?)",
            (name, name_key(name), token),
        )
    return token


def player_id_from_session(conn, token):
    row = conn.execute("SELECT id FROM players WHERE session_token = ?", (token,)).fetchone()
    return row["id"] if row else None


def set_photo(conn, player_id, jpeg):
    """Enregistre ou remplace la photo d'un joueur, déjà recadrée par son téléphone.

    Seulement dans le lobby : une fois la partie lancée, chacun garde le visage que son
    chasseur a vu.
    """
    if len(jpeg) > PHOTO_MAX:
        raise GameError("Cette photo est trop lourde.")
    if not jpeg.startswith(b"\xff\xd8\xff"):
        raise GameError("Ce fichier n'est pas une photo que je sais afficher.")
    with transaction(conn):
        if _status(conn) != "lobby":
            raise GameError("Trop tard, les photos sont figées depuis le début de la partie.")
        conn.execute(
            "INSERT OR REPLACE INTO photos (player_id, token, jpeg) VALUES (?, ?, ?)",
            (player_id, secrets.token_urlsafe(16), jpeg),
        )


def photo(conn, token):
    row = conn.execute("SELECT jpeg FROM photos WHERE token = ?", (token,)).fetchone()
    return row["jpeg"] if row else None


def photos_of(conn, names):
    """{prénom: jeton de sa photo}, seulement pour les prénoms que l'écran affiche déjà."""
    rows = conn.execute(
        "SELECT p.name, f.token FROM photos f JOIN players p ON p.id = f.player_id"
    )
    return {row["name"]: row["token"] for row in rows if row["name"] in names}


def kick_from_lobby(conn, player_id):
    with transaction(conn):
        _require(conn, "lobby")
        if conn.execute("DELETE FROM players WHERE id = ?", (player_id,)).rowcount == 0:
            raise GameError("Ce joueur n'est plus inscrit.")


def clear_lobby(conn):
    """Désinscrit tout le monde, photos comprises, sans qu'une partie ait eu lieu."""
    with transaction(conn):
        _require(conn, "lobby")
        conn.execute("DELETE FROM players")


def create_reconnect(conn, player_id):
    """Prépare un lien à usage unique. En créer un nouveau remplace le précédent."""
    with transaction(conn):
        if _player(conn, player_id) is None:
            raise GameError("Ce joueur n'existe plus.")
        conn.execute(
            "UPDATE players SET reconnect_token = ? WHERE id = ?",
            (secrets.token_urlsafe(16), player_id),
        )


def close_reconnect(conn, player_id):
    with transaction(conn):
        conn.execute("UPDATE players SET reconnect_token = NULL WHERE id = ?", (player_id,))


def reconnect_name(conn, reconnect_token):
    row = conn.execute(
        "SELECT name FROM players WHERE reconnect_token = ?", (reconnect_token,)
    ).fetchone()
    return row["name"] if row else None


def use_reconnect(conn, reconnect_token):
    """Consomme le lien et renvoie un nouveau jeton de session. L'ancien ne vaut plus rien."""
    token = secrets.token_urlsafe(32)
    with transaction(conn):
        updated = conn.execute(
            """UPDATE players SET session_token = ?, reconnect_token = NULL
               WHERE reconnect_token = ?""",
            (token, reconnect_token),
        ).rowcount
        if not updated:
            raise GameError("Ce lien a déjà servi ou n'est plus valable.")
    return token


# --- Déroulement de la partie ---------------------------------------------------


def load_missions(path):
    """Renvoie (prioritaires, autres). Une mission par ligne, prioritaire si elle commence
    par « ! » ; lignes vides, commentaires # et doublons ignorés."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = [line.strip() for line in f]
    except (OSError, UnicodeDecodeError):
        raise GameError("Le fichier des missions est introuvable ou illisible.") from None
    priority, others = {}, {}  # des dict pour garder l'ordre du fichier sans doublon
    for line in lines:
        text = line.removeprefix("!").strip()
        if text and not line.startswith("#"):
            (priority if line.startswith("!") else others)[text] = None
    return list(priority), [text for text in others if text not in priority]


def start_game(conn, missions, rng=SystemRandom(), priority=()):
    """Les missions prioritaires servent toutes avant qu'on pioche dans les autres.
    Qui reçoit laquelle reste tiré au sort : l'organisateur joue aussi."""
    with transaction(conn):
        _require(conn, "lobby")
        loop = [row["id"] for row in conn.execute("SELECT id FROM players ORDER BY id")]
        if len(loop) < MIN_PLAYERS:
            raise GameError(f"Il faut au moins {MIN_PLAYERS} joueurs pour commencer.")
        available = len(priority) + len(missions)
        if available < len(loop):
            raise GameError(f"Pas assez de missions : {available} pour {len(loop)} joueurs.")
        drawn = list(rng.sample(priority, min(len(priority), len(loop))))
        drawn += rng.sample(missions, len(loop) - len(drawn))
        rng.shuffle(drawn)  # sinon les prioritaires se suivraient dans la boucle
        rng.shuffle(loop)
        _log(conn, "start", detail=str(len(loop)))
        for i, text in enumerate(drawn):
            mission_id = conn.execute(
                "INSERT INTO missions (text) VALUES (?)", (text,)
            ).lastrowid
            target_id = loop[(i + 1) % len(loop)]
            conn.execute(
                "UPDATE players SET target_id = ?, mission_id = ? WHERE id = ?",
                (target_id, mission_id, loop[i]),
            )
            _log(conn, "deal", loop[i], target_id, mission_id)
        conn.execute("UPDATE game SET status = 'running', started_at = ?", (time.time(),))


def declare_kill(conn, killer_id, target_id):
    """target_id est la cible affichée à l'écran : on refuse si elle a changé depuis."""
    with transaction(conn):
        _require(conn, "running")
        killer = _player(conn, killer_id)
        if killer is None or killer["status"] != "alive":
            raise GameError("Tu n'es plus en jeu.")
        if killer["target_id"] != target_id:
            raise GameError("Ta cible a changé entre-temps. Vérifie qui tu dois éliminer.")
        if conn.execute(
            f"SELECT 1 FROM kills WHERE killer_id = ? AND status IN {OPEN}", (killer_id,)
        ).fetchone():
            raise GameError("Ta déclaration est déjà enregistrée.")
        conn.execute(
            """INSERT INTO kills (killer_id, victim_id, mission_id, declared_at)
               VALUES (?, ?, ?, ?)""",
            (killer_id, target_id, killer["mission_id"], time.time()),
        )
        _log(conn, "declare", killer_id, target_id, killer["mission_id"])


def cancel_kill(conn, kill_id, killer_id=None):
    """Le tueur retire sa déclaration. Sans killer_id : décision de l'organisateur."""
    with transaction(conn):
        _require(conn, "running")
        kill = _open_kill(conn, kill_id)
        if killer_id not in (None, kill["killer_id"]):
            raise GameError("Cette déclaration n'est pas la tienne.")
        _close_kill(conn, kill_id, "cancelled")
        _log_kill(conn, "overrule" if killer_id is None else "withdraw", kill)


def contest_kill(conn, kill_id, victim_id):
    with transaction(conn):
        _require(conn, "running")
        kill = _open_kill(conn, kill_id)
        if victim_id != kill["victim_id"]:
            raise GameError("Cette déclaration ne te concerne pas.")
        if kill["status"] == "contested":
            return  # double clic : le journal ne garde qu'une contestation
        conn.execute("UPDATE kills SET status = 'contested' WHERE id = ?", (kill_id,))
        _log_kill(conn, "contest", kill)


def confirm_kill(conn, kill_id, victim_id=None):
    """La victime confirme. Sans victim_id : l'organisateur valide d'office."""
    with transaction(conn):
        _require(conn, "running")
        kill = _open_kill(conn, kill_id)
        if victim_id not in (None, kill["victim_id"]):
            raise GameError("Cette déclaration ne te concerne pas.")
        victim = _player(conn, kill["victim_id"])

        _snapshot(conn, f"Élimination de {victim['name']}", kill_id, victim["id"])
        _close_kill(conn, kill_id, "confirmed")
        _log_kill(conn, "validate" if victim_id is None else "confirm", kill)
        _cancel_open_kills(conn, victim["id"])  # la victime avait peut-être déclaré un meurtre
        _leave_loop(conn, victim["id"], "dead")

        if victim["target_id"] == kill["killer_id"]:
            _leave_loop(conn, kill["killer_id"], "alive")  # plus personne à chasser
            _finish(conn, "last")
        else:
            conn.execute(
                "UPDATE players SET target_id = ?, mission_id = ? WHERE id = ?",
                (victim["target_id"], victim["mission_id"], kill["killer_id"]),
            )
            _log(conn, "inherit", kill["killer_id"], victim["target_id"], victim["mission_id"])


def remove_player(conn, player_id):
    """Un vivant quitte la soirée : son chasseur prend sa cible mais garde sa mission."""
    with transaction(conn):
        _require(conn, "running")
        gone = _player(conn, player_id)
        if gone is None or gone["status"] != "alive":
            raise GameError("Ce joueur n'est déjà plus en jeu.")
        hunter = conn.execute(
            "SELECT * FROM players WHERE target_id = ? AND status = 'alive'", (player_id,)
        ).fetchone()

        _snapshot(conn, f"Retrait de {gone['name']}", player_id=player_id)
        _log(conn, "remove", victim=player_id)
        _cancel_open_kills(conn, player_id)
        _leave_loop(conn, player_id, "removed")

        if gone["target_id"] == hunter["id"]:
            _leave_loop(conn, hunter["id"], "alive")
            _finish(conn, "last")
        else:
            conn.execute(
                "UPDATE players SET target_id = ? WHERE id = ?",
                (gone["target_id"], hunter["id"]),
            )
            _log(conn, "inherit", hunter["id"], gone["target_id"], hunter["mission_id"])


def end_game(conn):
    with transaction(conn):
        _require(conn, "running")
        _snapshot(conn, "Fin de la partie")
        _finish(conn, "manual")


def undo_last(conn, snapshot_id):
    """Annule le dernier événement. snapshot_id est celui affiché à l'écran :
    un double clic ne peut donc pas en annuler deux."""
    with transaction(conn):
        last = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if last is None:
            raise GameError("Il n'y a rien à annuler.")
        if last["id"] != snapshot_id:
            raise GameError("Cet événement n'est plus le dernier. Vérifie avant d'annuler.")

        state = json.loads(last["state"])
        _cancel_open_kills(conn)
        if last["kill_id"] is not None:
            _close_kill(conn, last["kill_id"], "undone")
        conn.execute(
            """UPDATE game SET status = :status, started_at = :started_at,
                               ended_at = :ended_at, end_reason = :end_reason""",
            state["game"],
        )
        conn.executemany(
            """UPDATE players SET status = :status, target_id = :target_id,
                                  mission_id = :mission_id WHERE id = :id""",
            state["players"],
        )
        conn.execute("DELETE FROM snapshots WHERE id = ?", (last["id"],))
        _log(conn, "undo", detail=last["label"])


def new_game(conn, keep_players, archive=None):
    """Retour au lobby. Les joueurs retirés en cours de partie ne sont pas gardés.

    archive reçoit le récit juste avant l'effacement : s'il échoue, rien n'est effacé.
    """
    with transaction(conn):
        _require(conn, "finished")
        if archive:
            archive(_recap(conn))
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM snapshots")
        conn.execute("DELETE FROM kills")
        conn.execute("UPDATE players SET target_id = NULL, mission_id = NULL")
        conn.execute("DELETE FROM missions")
        if keep_players:
            conn.execute("DELETE FROM players WHERE status = 'removed'")
            conn.execute("UPDATE players SET status = 'alive'")
        else:
            conn.execute("DELETE FROM players")
        conn.execute(
            """UPDATE game SET status = 'lobby', started_at = NULL,
                               ended_at = NULL, end_reason = NULL"""
        )


# --- Vues : ce que chaque écran a le droit de savoir -------------------------------
#
# C'est ici, et seulement ici, que se décide ce qui sort de la base. Les templates
# ne reçoivent rien d'autre, donc un secret absent d'une vue ne peut pas fuiter.

KILL_DETAILS = """
    SELECT k.id, k.status, k.declared_at, k.resolved_at,
           killer.name AS killer, victim.name AS victim, m.text AS mission
    FROM kills k
    JOIN players killer ON killer.id = k.killer_id
    JOIN players victim ON victim.id = k.victim_id
    JOIN missions m ON m.id = k.mission_id
"""


def _players_by_name(conn):
    """Toujours par ordre alphabétique, pour ne rien trahir de la boucle."""
    return conn.execute("SELECT * FROM players ORDER BY name_key").fetchall()


def player_view(conn, session_token):
    with reading(conn):
        status = _status(conn)
        me = conn.execute(
            "SELECT * FROM players WHERE session_token = ?", (session_token,)
        ).fetchone()

        if status == "finished":
            results = _results(conn)
            return {"screen": "finished", "results": results, "photos": _result_photos(conn, results)}
        if me is None:
            return {"screen": "join" if status == "lobby" else "locked"}
        if status == "lobby":
            count = conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
            return {"screen": "lobby", "name": me["name"], "count": count,
                    "photos": photos_of(conn, [me["name"]])}
        if me["status"] == "removed":
            return {"screen": "removed", "name": me["name"],
                    "photos": photos_of(conn, [me["name"]])}
        if me["status"] == "dead":
            death = conn.execute(
                KILL_DETAILS + "WHERE k.victim_id = ? AND k.status = 'confirmed'", (me["id"],)
            ).fetchone()
            return {
                "screen": "dead",
                "name": me["name"],
                "killer": death["killer"],
                "mission": death["mission"],
                "time": death["resolved_at"],
                "photos": photos_of(conn, [me["name"], death["killer"]]),
            }

        target = _player(conn, me["target_id"])
        mission = conn.execute(
            "SELECT text FROM missions WHERE id = ?", (me["mission_id"],)
        ).fetchone()
        mine = conn.execute(
            f"SELECT id, status FROM kills WHERE killer_id = ? AND status IN {OPEN}", (me["id"],)
        ).fetchone()
        against_me = conn.execute(
            KILL_DETAILS + f"WHERE k.victim_id = ? AND k.status IN {OPEN}", (me["id"],)
        ).fetchone()
        shown = [me["name"], target["name"]] + ([against_me["killer"]] if against_me else [])
        return {
            "screen": "playing",
            "photos": photos_of(conn, shown),
            "name": me["name"],
            "target_id": target["id"],
            "target": target["name"],
            "mission": mission["text"],
            "declared": dict(mine) if mine else None,
            "accusation": {
                key: against_me[key] for key in ("id", "status", "killer", "mission")
            }
            if against_me
            else None,
        }


def hub_view(conn):
    """Écran public : jamais de tueur ni de nombre de meurtres avant la fin."""
    with reading(conn):
        status = _status(conn)
        if status == "finished":
            results = _results(conn)
            return {"status": status, "results": results, "photos": _result_photos(conn, results)}
        players = _players_by_name(conn)
        deaths = conn.execute(
            KILL_DETAILS + "WHERE k.status = 'confirmed' ORDER BY k.resolved_at DESC, k.id DESC"
        )
        return {
            "status": status,
            "alive": [p["name"] for p in players if p["status"] == "alive"],
            "out": [
                {"name": p["name"], "status": p["status"]}
                for p in players
                if p["status"] != "alive"
            ],
            "total": len(players),
            "photos": photos_of(conn, [p["name"] for p in players]),
            "feed": [
                {"time": d["resolved_at"], "victim": d["victim"], "mission": d["mission"]}
                for d in deaths
            ],
        }


def admin_view(conn):
    """L'organisateur joue aussi : un meurtre ouvert ne montre que la victime et l'heure."""
    with reading(conn):
        open_kills = conn.execute(
            KILL_DETAILS + f"WHERE k.status IN {OPEN} ORDER BY k.declared_at, k.id"
        )
        last = conn.execute(
            "SELECT id, label, created_at, state FROM snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        undo = None
        if last:
            # Le joueur concerné, déjà nommé dans le label. Rien d'autre ne sort de state.
            about = _player(conn, json.loads(last["state"]).get("about"))
            undo = {key: last[key] for key in ("id", "label", "created_at")}
            undo["name"] = about["name"] if about else None
        players = _players_by_name(conn)
        return {
            "status": _status(conn),
            "players": [
                {key: p[key] for key in ("id", "name", "status", "reconnect_token")}
                for p in players
            ],
            "photos": photos_of(conn, [p["name"] for p in players]),
            "open_kills": [
                {"id": k["id"], "status": k["status"], "victim": k["victim"],
                 "time": k["declared_at"]}
                for k in open_kills
            ],
            "undo": undo,
        }


def recap(conn):
    """Le récit complet : tous les secrets de la partie, donc jamais avant la fin."""
    with reading(conn):
        if _status(conn) != "finished":
            raise GameError("Le récit complet sera dévoilé à la fin de la partie.")
        return _recap(conn)


def _recap(conn):
    events = [
        dict(row)
        for row in conn.execute(
            """SELECT e.at AS time, e.kind, e.detail,
                      killer.name AS killer, victim.name AS victim, m.text AS mission
               FROM events e
               LEFT JOIN players killer ON killer.id = e.killer_id
               LEFT JOIN players victim ON victim.id = e.victim_id
               LEFT JOIN missions m ON m.id = e.mission_id
               ORDER BY e.id"""
        )
    ]
    photos = conn.execute(
        "SELECT p.name, f.jpeg FROM photos f JOIN players p ON p.id = f.player_id"
    )
    return {
        "results": _results(conn),
        "deal": [e for e in events if e["kind"] == "deal"],  # dans l'ordre de la boucle
        "events": [e for e in events if e["kind"] != "deal"],
        "photos": {row["name"]: row["jpeg"] for row in photos},
    }


def _result_photos(conn, results):
    return photos_of(conn, [p["name"] for p in results["ranking"]])


def _results(conn):
    kills = conn.execute(
        KILL_DETAILS + "WHERE k.status = 'confirmed' ORDER BY k.resolved_at, k.id"
    ).fetchall()
    scores = {
        row["killer_id"]: row["n"]
        for row in conn.execute(
            """SELECT killer_id, COUNT(*) AS n FROM kills
               WHERE status = 'confirmed' GROUP BY killer_id"""
        )
    }
    ranking = [
        {"name": p["name"], "status": p["status"], "kills": scores.get(p["id"], 0)}
        for p in _players_by_name(conn)
    ]
    # Tri stable : à égalité de meurtres, les survivants d'abord, puis l'alphabet.
    ranking.sort(key=lambda p: (-p["kills"], p["status"] != "alive"))
    for player in ranking:
        player["rank"] = 1 + sum(other["kills"] > player["kills"] for other in ranking)

    best = max((p["kills"] for p in ranking), default=0)
    # Un retrait annulé puis refait a deux lignes au journal : seule la dernière compte.
    departures = conn.execute(
        """SELECT p.name, MAX(e.at) AS time FROM players p
           JOIN events e ON e.victim_id = p.id AND e.kind = 'remove'
           WHERE p.status = 'removed' GROUP BY p.id"""
    )
    timeline = [
        {"time": k["resolved_at"], "killer": k["killer"], "victim": k["victim"],
         "mission": k["mission"]}
        for k in kills
    ] + [
        {"time": d["time"], "killer": None, "victim": d["name"], "mission": None}
        for d in departures
    ]
    game = conn.execute("SELECT * FROM game").fetchone()
    return {
        "started_at": game["started_at"],
        "ended_at": game["ended_at"],
        "end_reason": game["end_reason"],
        "contests": conn.execute(
            "SELECT COUNT(*) FROM events WHERE kind = 'contest'"
        ).fetchone()[0],
        "survivors": [p for p in ranking if p["status"] == "alive"],
        "best_killers": [p["name"] for p in ranking if best and p["kills"] == best],
        "best_score": best,
        "ranking": ranking,
        "kill_count": len(kills),
        # Meurtres et départs, dans l'ordre ; killer vaut None pour un départ.
        "timeline": sorted(timeline, key=lambda event: event["time"]),
    }
