"""Personne n'apprend ce qu'il ne doit pas savoir, même en lisant le code source ou les logs."""

import logging

import pytest

import engine
from helpers import MISSIONS, FixedOrder, assert_invariant, kills, mission_text, players

NAMES = ["Ana", "Bob", "Cid", "Dan", "Eve", "Fay"]  # chacun cible le suivant


@pytest.fixture
def game(party):
    party.join(*NAMES)
    engine.start_game(party.conn, MISSIONS, FixedOrder())
    party.admin = party.app.test_client()
    party.admin.post("/admin/login", data={"pin": "4321"})
    return party


def open_kill(game, killer):
    who = players(game.conn)[killer]
    engine.declare_kill(game.conn, who["id"], who["target_id"])
    return kills(game.conn)[-1]["id"]


def public_answers(game):
    """Tout ce que renvoient le hub et l'admin, en-têtes compris."""
    responses = [game.hub.get("/hub"), game.hub.get("/hub/poll"),
                 game.admin.get("/admin"), game.admin.get("/admin/poll")]
    return "\n".join(f"{r.headers}\n{r.text}" for r in responses)


def situation(game):
    """Un mort, un meurtre en attente et un contesté."""
    engine.confirm_kill(game.conn, open_kill(game, "Ana"))  # Ana tue Bob
    open_kill(game, "Cid")
    contested = open_kill(game, "Eve")
    engine.contest_kill(game.conn, contested, players(game.conn)["Fay"]["id"])


def test_hub_and_admin_only_show_accomplished_missions(game):
    accomplished = mission_text(game.conn, "Ana")
    situation(game)
    text = public_answers(game)
    assert accomplished in text
    for mission in MISSIONS:
        assert mission == accomplished or mission not in text


def test_hub_and_admin_are_blind_to_who_hunts_whom(game):
    """Le test le plus fort : on change tous les secrets, les pages restent identiques.

    Si une cible, un tueur ou une mission en cours influençait la moindre lettre d'une
    réponse, elle différerait entre les deux boucles.
    """
    situation(game)
    before = public_answers(game)
    ids = {name: p["id"] for name, p in players(game.conn).items()}
    missions = {name: p["mission_id"] for name, p in players(game.conn).items()}

    # Nouvelle boucle Ana → Dan → Fay → Cid → Eve → Ana. Dan et Fay restent accusés,
    # mais par d'autres tueurs, et les missions tournent.
    with engine.transaction(game.conn):
        loop = ["Ana", "Dan", "Fay", "Cid", "Eve"]
        for i, name in enumerate(loop):
            game.conn.execute(
                "UPDATE players SET target_id = ?, mission_id = ? WHERE id = ?",
                (ids[loop[(i + 1) % 5]], missions[loop[(i + 2) % 5]], ids[name]),
            )
        for victim, killer in [("Dan", "Ana"), ("Fay", "Dan")]:
            game.conn.execute(
                """UPDATE kills SET killer_id = ?, mission_id =
                       (SELECT mission_id FROM players WHERE id = ?)
                   WHERE victim_id = ? AND status IN ('pending', 'contested')""",
                (ids[killer], ids[killer], ids[victim]),
            )
    assert_invariant(game.conn)
    assert public_answers(game) == before


def test_hub_never_betrays_an_open_kill(game):
    before = game.see_hub()
    kill_id = open_kill(game, "Ana")
    assert game.see_hub() == before
    engine.contest_kill(game.conn, kill_id, players(game.conn)["Bob"]["id"])
    assert game.see_hub() == before


def test_hub_never_names_a_killer_nor_counts_kills(game):
    situation(game)
    feed = engine.hub_view(game.conn)["feed"]
    assert [set(event) for event in feed] == [{"time", "victim", "mission"}]
    html = game.see_hub()
    assert html.count("Ana") == 1, "Ana n'apparaît que dans la liste des vivants"


def test_lists_are_alphabetical(game):
    situation(game)
    view = engine.hub_view(game.conn)
    assert view["alive"] == sorted(view["alive"])
    names = [p["name"] for p in engine.admin_view(game.conn)["players"]]
    assert names == sorted(names)


def test_players_only_receive_their_own_secrets(game):
    situation(game)
    everyone = players(game.conn)
    by_id = {p["id"]: name for name, p in everyone.items()}
    open_by_victim = {
        by_id[k["victim_id"]]: by_id[k["killer_id"]]
        for k in kills(game.conn) if k["status"] in ("pending", "contested")
    }
    for name, me in everyone.items():
        html = game.see(name)
        if me["status"] == "dead":
            allowed_names, allowed_missions = {name, "Ana"}, {MISSIONS[0]}
        else:
            allowed_names = {name, by_id[me["target_id"]]}
            allowed_missions = {mission_text(game.conn, name)}
            if name in open_by_victim:  # on m'accuse : je vois mon tueur et sa mission
                allowed_names.add(open_by_victim[name])
                allowed_missions.add(mission_text(game.conn, open_by_victim[name]))
        assert {n for n in NAMES if n in html} == allowed_names
        assert {m for m in MISSIONS if m in html} == allowed_missions


def test_strangers_learn_nothing(game):
    situation(game)
    html = game.app.test_client().get("/").text
    assert not any(secret in html for secret in NAMES + MISSIONS)


def test_logs_contain_no_secret(game, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    ana, bob = players(game.conn)["Ana"], players(game.conn)["Bob"]
    game.post(game.phones["Ana"], "/kill/declare", target_id=ana["target_id"])
    game.post(game.phones["Ana"], "/kill/declare", target_id=ana["target_id"])
    game.post(game.phones["Bob"], "/kill/confirm", kill_id=kills(game.conn)[-1]["id"])
    game.post(game.admin, "/admin/reconnect", player_id=bob["id"])
    token = players(game.conn)["Bob"]["reconnect_token"]
    session = players(game.conn)["Bob"]["session_token"]

    # Même une panne en pleine reconnexion ne doit pas écrire le jeton.
    def broken(*args):
        raise RuntimeError("panne simulée")

    monkeypatch.setattr(engine, "use_reconnect", broken)
    game.app.config["PROPAGATE_EXCEPTIONS"] = False
    response = game.app.test_client().post(f"/r/{token}")
    assert response.status_code == 500 and "souci technique" in response.text

    assert "killer.declare_kill : ok" in caplog.text and "panne simulée" in caplog.text
    for secret in [*NAMES, *MISSIONS, token, session]:
        assert secret not in caplog.text
