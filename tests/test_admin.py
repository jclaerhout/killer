"""Page de l'organisateur."""

import re

import pytest

import app as web
import engine
from helpers import MISSIONS, FixedOrder, game_status, kills, players

NAMES = ["Ana", "Bob", "Cid", "Dan"]


@pytest.fixture
def admin(party):
    client = party.app.test_client()
    assert client.post("/admin/login", data={"pin": "4321"}).status_code == 303
    return client


@pytest.fixture
def game(party):
    party.join(*NAMES)
    engine.start_game(party.conn, MISSIONS, FixedOrder())
    return party


def kill(game, killer):
    """Une élimination confirmée, directement par le moteur."""
    who = players(game.conn)[killer]
    engine.declare_kill(game.conn, who["id"], who["target_id"])
    engine.confirm_kill(game.conn, kills(game.conn)[-1]["id"])


ACTIONS = ["start", "kick", "clear", "remove", "kill/confirm", "kill/cancel", "undo",
           "reconnect", "reconnect/close", "end", "new"]


def test_everything_needs_the_pin(party):
    party.join(*NAMES)
    stranger = party.phones["Ana"]
    assert "Code PIN" in stranger.get("/admin").text and "Bob" not in stranger.get("/admin").text
    for action in ACTIONS:
        assert stranger.post(f"/admin/{action}").headers["Location"] == "/admin"
        assert party.post(stranger, f"/admin/{action}").headers["HX-Redirect"] == "/admin"
    assert party.post(stranger, "/admin/start").data == b""
    assert stranger.get("/admin/poll").status_code == 303
    assert game_status(party.conn) == "lobby"


def test_pin_attempts_are_limited(party, monkeypatch):
    client = party.app.test_client()
    for _ in range(web.PIN_ATTEMPTS):
        assert client.post("/admin/login", data={"pin": "0000"}).status_code == 403
    assert client.post("/admin/login", data={"pin": "4321"}).status_code == 429
    # Un invité qui s'amuse ne bloque pas les autres téléphones.
    other = client.post("/admin/login", data={"pin": "4321"},
                        environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert other.status_code == 303
    monkeypatch.setattr(web, "PIN_WINDOW", 0)
    assert client.post("/admin/login", data={"pin": "4321"}).status_code == 303


def test_unusual_pins_do_not_crash(party):
    client = party.app.test_client()
    for pin in ("", "é", "4321 "):
        assert client.post("/admin/login", data={"pin": pin}).status_code == 403


def test_changing_the_pin_logs_admins_out(party, admin, config):
    from dataclasses import replace

    cookie = admin.get_cookie("killer_admin").value
    client = web.create_app(replace(config, admin_pin="9999")).test_client()
    client.set_cookie("killer_admin", cookie)
    assert "Code PIN" in client.get("/admin").text


def test_start(party, admin):
    party.join("Ana", "Bob")
    assert "au moins 3" in party.post(admin, "/admin/start").text
    party.join("Cid")
    assert "3 vivants sur 3" in party.post(admin, "/admin/start").text
    assert "déjà en cours" in party.post(admin, "/admin/start").text


def test_start_reads_the_missions_file_each_time(party, admin, config):
    party.join(*NAMES)
    config.missions_file.write_text("# vide\n", encoding="utf-8")
    assert "Pas assez de missions" in party.post(admin, "/admin/start").text
    config.missions_file.unlink()
    assert "introuvable" in party.post(admin, "/admin/start").text
    config.missions_file.write_text("\n".join(MISSIONS), encoding="utf-8")
    assert "4 vivants" in party.post(admin, "/admin/start").text


def test_kick_from_lobby(party, admin):
    party.join("Ana", "Bob")
    party.post(admin, "/admin/kick", player_id=players(party.conn)["Bob"]["id"])
    assert list(players(party.conn)) == ["Ana"]
    assert "Rejoindre" in party.see("Bob")


def test_settling_open_kills(game, admin):
    for action, expected in [("confirm", "dead"), ("cancel", "alive")]:
        ana = players(game.conn)["Ana"]
        engine.declare_kill(game.conn, ana["id"], ana["target_id"])
        open_kill = kills(game.conn)[-1]
        page = admin.get("/admin").text
        assert "Pas encore confirmé" in page
        for _ in range(2):  # un double clic ne fait rien de plus et ne plante pas
            response = game.post(admin, f"/admin/kill/{action}", kill_id=open_kill["id"])
            assert response.status_code == 200
        victim = [p for p in players(game.conn).values() if p["id"] == open_kill["victim_id"]][0]
        assert victim["status"] == expected


def test_undo_button_works_repeatedly_even_after_the_end(game, admin):
    for _ in range(3):
        kill(game, "Ana")
    assert "Partie terminée" in admin.get("/admin").text
    for alive in (2, 3, 4):
        snapshot = re.search(r'name="snapshot_id" value="(\d+)"', admin.get("/admin").text)
        html = game.post(admin, "/admin/undo", snapshot_id=snapshot.group(1)).text
        assert f"{alive} vivants sur 4" in html
        again = game.post(admin, "/admin/undo", snapshot_id=snapshot.group(1)).text
        assert f"{alive} vivants sur 4" in again
    assert "Dernier événement" not in admin.get("/admin").text


def test_removed_player_is_told(game, admin):
    game.post(admin, "/admin/remove", player_id=players(game.conn)["Bob"]["id"])
    assert "tu as quitté la partie" in game.see("Bob")
    assert "a quitté la partie" in game.see_hub()


def test_reconnect_panel_stays_until_used(game, admin):
    ana = players(game.conn)["Ana"]["id"]
    html = game.post(admin, "/admin/reconnect", player_id=ana).text
    link = re.search(r"http://killer\.test:8000(/r/[\w-]+)", html).group(1)
    assert "<svg" in html and link in admin.get("/admin").text
    assert game.app.test_client().post(link).status_code == 303
    assert "/r/" not in admin.get("/admin").text

    game.post(admin, "/admin/reconnect", player_id=ana)
    assert "/r/" not in game.post(admin, "/admin/reconnect/close", player_id=ana).text


def test_end_then_new_game(game, admin):
    game.post(admin, "/admin/end")
    assert "Survivants" in game.see_hub() and "Survivants" in game.see("Ana")
    game.post(admin, "/admin/new", keep="1")
    assert "Tu es inscrit" in game.see("Ana")
    game.post(admin, "/admin/start")
    game.post(admin, "/admin/end")
    game.post(admin, "/admin/new", keep="0")
    assert "Rejoindre" in game.see("Ana") and players(game.conn) == {}


def test_absurd_identifiers_never_crash(game, admin):
    for action in ("kick", "remove", "kill/confirm", "kill/cancel", "undo", "reconnect",
                   "reconnect/close"):
        for value in ("", "abc", "0", "999", "9" * 40):
            data = {"player_id": value, "kill_id": value, "snapshot_id": value}
            assert game.post(admin, f"/admin/{action}", **data).status_code == 200
    assert "4 vivants sur 4" in admin.get("/admin").text


def test_every_destructive_button_asks_first(game, admin):
    """Chaque formulaire de l'admin est dans une étape de confirmation, sauf les liens."""
    ana = players(game.conn)["Ana"]
    engine.declare_kill(game.conn, ana["id"], ana["target_id"])
    kill(game, "Cid")
    html = admin.get("/admin").text
    game.post(admin, "/admin/end")
    html += admin.get("/admin").text
    for form in re.finditer(r'<form[^>]*action="(/admin/[^"]+)"', html):
        if "reconnect" not in form.group(1):
            assert html[: form.start()].rstrip().endswith("</p>"), form.group(1)
            assert '<div class="confirm-box">' in html[form.start() - 400 : form.start()]
