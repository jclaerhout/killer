"""Photos de profil : envoi, affichage partout où il y a un prénom, et respect des secrets."""

import re

import pytest

import engine
from helpers import MISSIONS, FixedOrder, kills, players

NAMES = ["Ana", "Bob", "Cid", "Dan"]  # chacun cible le suivant


def jpeg(name):
    return b"\xff\xd8\xff" + name.encode()


def send(client, data):
    return client.post("/photo", data=data, content_type="image/jpeg")


def shown(party, html):
    """Les prénoms dont la photo figure dans la page."""
    owner = {token: name for name, token in engine.photos_of(party.conn, NAMES).items()}
    return {owner[token] for token in re.findall(r'src="/photo/([^"]+)"', html)}


@pytest.fixture
def lobby(party):
    party.join(*NAMES)
    for name in NAMES:
        assert send(party.phones[name], jpeg(name)).status_code == 204
    party.admin = party.app.test_client()
    party.admin.post("/admin/login", data={"pin": "4321"})
    return party


@pytest.fixture
def game(lobby):
    engine.start_game(lobby.conn, MISSIONS, FixedOrder())
    return lobby


def declare(game, killer):
    who = players(game.conn)[killer]
    engine.declare_kill(game.conn, who["id"], who["target_id"])
    return kills(game.conn)[-1]["id"]


def test_photo_is_served_and_cached(lobby):
    url = "/photo/" + engine.photos_of(lobby.conn, ["Ana"])["Ana"]
    response = lobby.hub.get(url)
    assert response.data == jpeg("Ana") and response.mimetype == "image/jpeg"
    assert "immutable" in response.headers["Cache-Control"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"

    # Une nouvelle photo a une nouvelle adresse, sinon les écrans garderaient l'ancienne.
    send(lobby.phones["Ana"], jpeg("autre"))
    missing = lobby.hub.get(url)
    assert missing.status_code == 404 and missing.headers["Cache-Control"] == "no-store"
    assert url not in lobby.see_hub() and shown(lobby, lobby.see_hub()) == set(NAMES)


def test_initial_replaces_a_missing_photo(party):
    party.join("élodie")
    assert re.search(r'<span class="avatar[^>]*>É</span>', party.see_hub())


@pytest.mark.parametrize("data, status, message", [
    (b"<script>", 400, "pas une photo"),
    (b"", 400, "pas une photo"),
    (jpeg("x") + b"0" * engine.PHOTO_MAX, 413, "trop lourde"),
])
def test_bad_files_are_refused(lobby, data, status, message):
    before = engine.photos_of(lobby.conn, NAMES)
    response = send(lobby.phones["Ana"], data)
    assert response.status_code == status and message in response.text
    assert engine.photos_of(lobby.conn, NAMES) == before


def test_photos_are_frozen_once_the_game_starts(lobby):
    assert "data-photo" in lobby.see("Ana")
    before = engine.photos_of(lobby.conn, NAMES)
    engine.start_game(lobby.conn, MISSIONS, FixedOrder())

    def refused():
        response = send(lobby.phones["Ana"], jpeg("autre"))
        assert response.status_code == 400 and "figées" in response.text
        assert engine.photos_of(lobby.conn, NAMES) == before
        assert "data-photo" not in lobby.see("Ana")

    refused()
    engine.end_game(lobby.conn)
    refused()
    engine.new_game(lobby.conn, keep_players=True)
    assert send(lobby.phones["Ana"], jpeg("autre")).status_code == 204


def test_strangers_cannot_send_a_photo(lobby):
    assert send(lobby.app.test_client(), jpeg("x")).status_code == 400


def test_players_only_receive_the_photos_of_people_they_may_see(game):
    declare(game, "Dan")
    assert shown(game, game.see("Ana")) == {"Ana", "Bob", "Dan"}  # moi, ma cible, mon accusateur
    assert shown(game, game.see("Bob")) == {"Bob", "Cid"}
    engine.confirm_kill(game.conn, kills(game.conn)[-1]["id"])
    assert shown(game, game.see("Ana")) == {"Ana", "Dan"}


def test_hub_and_admin_photos_never_betray_an_open_kill(game):
    hub = game.see_hub()
    assert shown(game, hub) == set(NAMES)
    token = engine.photos_of(game.conn, NAMES)
    before = game.admin.get("/admin").text
    declare(game, "Ana")
    assert game.see_hub() == hub
    after = game.admin.get("/admin").text
    for name in NAMES:  # une photo de plus pour la victime, et pour elle seule
        assert after.count(token[name]) - before.count(token[name]) == (name == "Bob")


def test_admin_shows_who_the_last_event_is_about(game):
    engine.confirm_kill(game.conn, declare(game, "Ana"))
    assert engine.admin_view(game.conn)["undo"]["name"] == "Bob"
    engine.remove_player(game.conn, players(game.conn)["Cid"]["id"])
    assert engine.admin_view(game.conn)["undo"]["name"] == "Cid"
    engine.end_game(game.conn)
    assert engine.admin_view(game.conn)["undo"]["name"] is None


def test_everyone_is_in_the_results(game):
    engine.confirm_kill(game.conn, declare(game, "Ana"))
    engine.end_game(game.conn)
    assert shown(game, game.see_hub()) == shown(game, game.see("Cid")) == set(NAMES)


def test_photos_live_and_die_with_their_player(game):
    engine.remove_player(game.conn, players(game.conn)["Dan"]["id"])
    engine.end_game(game.conn)
    engine.new_game(game.conn, keep_players=True)
    assert set(engine.photos_of(game.conn, NAMES)) == {"Ana", "Bob", "Cid"}
    engine.kick_from_lobby(game.conn, players(game.conn)["Ana"]["id"])
    count = "SELECT COUNT(*) FROM photos"
    assert game.conn.execute(count).fetchone()[0] == 2


def test_an_existing_database_gets_the_photos_table(conn):
    engine.join(conn, "Ana")
    conn.execute("DROP TABLE photos")  # comme une base créée par la première version
    engine.init_db(conn)
    engine.set_photo(conn, players(conn)["Ana"]["id"], jpeg("Ana"))
    assert list(engine.photos_of(conn, ["Ana"])) == ["Ana"]
