"""Outils communs aux tests. Toutes les missions sont fausses : « mission secrète 1 »…"""

import engine

MISSIONS = [f"mission secrète {i:02d}" for i in range(1, 41)]


class FixedOrder:
    """Remplace le hasard : la boucle suit l'ordre d'inscription (A→B→C→…→A)."""

    def shuffle(self, items):
        pass

    def sample(self, items, count):
        return items[:count]


def players(conn):
    return {p["name"]: dict(p) for p in conn.execute("SELECT * FROM players ORDER BY id")}


def game_status(conn):
    return conn.execute("SELECT status FROM game").fetchone()["status"]


def kills(conn):
    return [dict(k) for k in conn.execute("SELECT * FROM kills ORDER BY id")]


def mission_text(conn, name):
    return conn.execute(
        "SELECT text FROM missions WHERE id = ?", (players(conn)[name]["mission_id"],)
    ).fetchone()["text"]


def state(conn):
    """Tout ce qu'une annulation doit restaurer à l'identique."""
    game = dict(conn.execute("SELECT * FROM game").fetchone())
    rows = conn.execute("SELECT id, status, target_id, mission_id FROM players ORDER BY id")
    return game, [tuple(r) for r in rows]


def assert_invariant(conn):
    """Vérification écrite indépendamment de engine.check_invariant."""
    if game_status(conn) != "running":
        assert not [k for k in kills(conn) if k["status"] in ("pending", "contested")]
        return
    alive = [p for p in players(conn).values() if p["status"] == "alive"]
    assert len(alive) >= 2
    targets = {p["id"]: p["target_id"] for p in alive}
    assert all(hunter != target for hunter, target in targets.items())
    assert sorted(targets.values()) == sorted(targets)
    walk = [alive[0]["id"]]
    while targets[walk[-1]] != walk[0]:
        walk.append(targets[walk[-1]])
        assert len(walk) <= len(alive)
    assert len(walk) == len(alive)
    assert all(p["mission_id"] for p in alive)
    assert len({p["mission_id"] for p in alive}) == len(alive)


class Table:
    """Une partie manipulée par prénoms, pour des tests qui se lisent comme les règles."""

    def __init__(self, conn, names):
        self.conn = conn
        for name in names:
            engine.join(conn, name)
        engine.start_game(conn, MISSIONS, FixedOrder())

    def id(self, name):
        return players(self.conn)[name]["id"]

    def target(self, name):
        target_id = players(self.conn)[name]["target_id"]
        return next(n for n, p in players(self.conn).items() if p["id"] == target_id)

    def alive(self):
        return [n for n, p in players(self.conn).items() if p["status"] == "alive"]

    def declare(self, killer, victim=None):
        """Renvoie l'identifiant du meurtre déclaré."""
        engine.declare_kill(self.conn, self.id(killer), self.id(victim or self.target(killer)))
        return kills(self.conn)[-1]["id"]

    def kill(self, killer):
        victim = self.target(killer)
        engine.confirm_kill(self.conn, self.declare(killer), self.id(victim))
        assert_invariant(self.conn)
        return victim

    def remove(self, name):
        engine.remove_player(self.conn, self.id(name))
        assert_invariant(self.conn)

    def undo(self):
        engine.undo_last(self.conn, engine.admin_view(self.conn)["undo"]["id"])
        assert_invariant(self.conn)


class Party:
    """Une partie jouée par HTTP : un client Flask, donc un cookie, par téléphone."""

    HTMX = {"HX-Request": "true"}

    def __init__(self, app):
        self.app = app
        self.conn = engine.connect(app.config["KILLER"].db_path)
        self.phones = {}
        self.hub = app.test_client()

    def join(self, *names):
        for name in names:
            phone = self.app.test_client()
            response = self.post(phone, "/join", name=name)
            assert response.status_code == 200 and "Tu es inscrit" in response.text
            self.phones[name] = phone

    def post(self, client, url, **data):
        return client.post(url, data=data, headers=self.HTMX)

    def see(self, name):
        """La page complète telle que le téléphone de ce joueur la reçoit."""
        response = self.phones[name].get("/")
        assert response.status_code == 200
        return response.text

    def see_hub(self):
        return self.hub.get("/hub").text
