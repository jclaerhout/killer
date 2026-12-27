"""Écran joueur et cycle complet d'un meurtre, par HTTP."""

import re
import threading

import pytest

import engine
from app import create_app
from helpers import (
    MISSIONS, FixedOrder, assert_invariant, game_status, kills, mission_text, players,
)

NAMES = ["Ana", "Bob", "Cid", "Dan"]  # chacun cible le suivant, Dan cible Ana


def hidden(html, url, field):
    """La valeur cachée que le bouton de cette page enverrait."""
    form = re.search(rf'<form[^>]*action="{url}".*?</form>', html, re.S)
    assert form, f"pas de bouton {url} sur cette page"
    return re.search(rf'name="{field}" value="(\d+)"', form.group()).group(1)


@pytest.fixture
def game(party):
    party.join(*NAMES)
    engine.start_game(party.conn, MISSIONS, FixedOrder())
    return party


def press(game, name, url, field):
    """Appuie sur un bouton réellement présent dans la page du joueur."""
    value = hidden(game.see(name), url, field)
    response = game.post(game.phones[name], url, **{field: value})
    assert response.status_code == 200
    return response.text


def declare(game, name):
    return press(game, name, "/kill/declare", "target_id")


def test_secret_is_hidden_by_default(game):
    html = game.see("Ana")
    details = re.search(r"<details[^>]*data-secret[^>]*>", html).group()
    assert "open" not in details
    before_secret = html[: html.index("<details")]
    assert "Bob" not in before_secret and mission_text(game.conn, "Ana") not in before_secret


def test_kill_cycle(game):
    accomplished = mission_text(game.conn, "Ana")
    inherited = mission_text(game.conn, "Bob")

    assert "En attente de confirmation" in declare(game, "Ana")
    victim = game.see("Bob")
    assert "Ana déclare t&#39;avoir tué" in victim or "Ana déclare t'avoir tué" in victim
    assert accomplished in victim

    dead = press(game, "Bob", "/kill/confirm", "kill_id")
    assert "Tu es mort" in dead and "Ana" in dead and accomplished in dead

    killer = game.see("Ana")
    assert "Cid" in killer and inherited in killer and accomplished not in killer


def test_contest_then_confirm(game):
    declare(game, "Ana")
    assert "Tu as contesté" in press(game, "Bob", "/kill/contest", "kill_id")
    assert "Ta cible conteste" in game.see("Ana")
    assert "Tu es mort" in press(game, "Bob", "/kill/confirm", "kill_id")


def test_killer_cancels(game):
    declare(game, "Ana")
    assert "J'ai tué ma cible" in press(game, "Ana", "/kill/cancel", "kill_id").replace("&#39;", "'")
    assert "déclare" not in game.see("Bob")


def test_double_click_and_stale_page(game):
    stale = hidden(game.see("Ana"), "/kill/declare", "target_id")
    declare(game, "Ana")
    again = game.post(game.phones["Ana"], "/kill/declare", target_id=stale)
    assert again.status_code == 200 and "déjà enregistrée" in again.text
    kill_id = hidden(game.see("Bob"), "/kill/confirm", "kill_id")
    for expected in ("Tu es mort", "déjà confirmé"):
        response = game.post(game.phones["Bob"], "/kill/confirm", kill_id=kill_id)
        assert response.status_code == 200 and expected in response.text
    late = game.post(game.phones["Ana"], "/kill/declare", target_id=stale)
    assert late.status_code == 200 and "cible a changé" in late.text
    assert len(kills(game.conn)) == 1


def test_a_player_cannot_answer_for_someone_else(game):
    declare(game, "Ana")
    kill_id = hidden(game.see("Bob"), "/kill/confirm", "kill_id")
    for url in ("/kill/confirm", "/kill/contest"):
        response = game.post(game.phones["Cid"], url, kill_id=kill_id)
        assert "ne te concerne pas" in response.text
    assert "pas la tienne" in game.post(game.phones["Cid"], "/kill/cancel", kill_id=kill_id).text
    assert kills(game.conn)[0]["status"] == "pending"


@pytest.mark.parametrize("value", ["", "abc", "-1", "0", "9" * 40, "1 OR 1=1"])
def test_absurd_identifiers_never_crash(game, value):
    for url, field in [("/kill/declare", "target_id"), ("/kill/confirm", "kill_id"),
                       ("/kill/contest", "kill_id"), ("/kill/cancel", "kill_id")]:
        assert game.post(game.phones["Ana"], url, **{field: value}).status_code == 200
        assert game.post(game.phones["Ana"], url).status_code == 200
        assert game.post(game.app.test_client(), url, **{field: value}).status_code == 200
    assert kills(game.conn) == []


def test_changes_only_through_post(game):
    for url in ("/join", "/kill/declare", "/kill/confirm", "/kill/contest", "/kill/cancel"):
        assert game.phones["Ana"].get(url).status_code == 405


def test_polling_ignores_what_happens_to_others(game):
    """La mort de quelqu'un d'autre ne doit pas rafraîchir (ni remasquer) mon écran."""
    known = re.search(r"fp=([0-9a-f]+)", game.see("Dan")).group(1)
    declare(game, "Ana")
    press(game, "Bob", "/kill/confirm", "kill_id")
    assert game.phones["Dan"].get(f"/player/poll?fp={known}").status_code == 204
    declare(game, "Cid")  # cette fois, c'est Dan qu'on accuse
    assert game.phones["Dan"].get(f"/player/poll?fp={known}").status_code == 200


def test_full_game_of_twelve_over_http(party):
    names = ["Ana", "Bob", "Cid", "Dan", "Eve", "Fay", "Gus", "Hal", "Ivy", "Jon", "Kim", "Léo"]
    party.join(*names)
    engine.start_game(party.conn, MISSIONS)
    assert "12</p>" in party.see_hub()

    for left in range(11, 0, -1):
        # Chaque tour, un vivant différent tue ; une fois sur trois la victime conteste d'abord.
        alive = [p for p in players(party.conn).values() if p["status"] == "alive"]
        hunter = alive[left % len(alive)]
        victim = next(p["name"] for p in alive if p["id"] == hunter["target_id"])
        declare(party, hunter["name"])
        if left % 3 == 0:
            press(party, victim, "/kill/contest", "kill_id")
        press(party, victim, "/kill/confirm", "kill_id")
        assert_invariant(party.conn)
        if left > 1:
            assert f"{left}</p>" in party.see_hub()

    assert game_status(party.conn) == "finished"
    survivor = next(p["name"] for p in players(party.conn).values() if p["status"] == "alive")
    for html in (party.see_hub(), *(party.see(name) for name in names)):
        winner = html.partition('<p class="winner">')[2].partition("</p>")[0]
        assert "Dernier survivant" in html and f"<span>{survivor}</span>" in winner
        assert html.count(" a tué <strong>") == 11


def test_simultaneous_confirmations_have_one_effect(game):
    """Huit requêtes en même temps pour le même meurtre : une seule passe."""
    declare(game, "Ana")
    kill_id = hidden(game.see("Bob"), "/kill/confirm", "kill_id")
    cookie = game.phones["Bob"].get_cookie("killer_player").value
    barrier = threading.Barrier(8)
    answers = []

    def confirm():
        phone = game.app.test_client()
        phone.set_cookie("killer_player", cookie)
        barrier.wait()
        answers.append(game.post(phone, "/kill/confirm", kill_id=kill_id))

    threads = [threading.Thread(target=confirm) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert [r.status_code for r in answers] == [200] * 8
    assert sum("déjà confirmé" in r.text for r in answers) == 7
    assert [k["status"] for k in kills(game.conn)] == ["confirmed"]
    assert game.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    assert_invariant(game.conn)


def test_simultaneous_duel_has_one_winner(party):
    """Deux survivants qui confirment en même temps : une seule mort."""
    party.join("Ana", "Bob", "Cid")
    engine.start_game(party.conn, MISSIONS, FixedOrder())
    declare(party, "Ana")
    press(party, "Bob", "/kill/confirm", "kill_id")
    declare(party, "Ana")
    declare(party, "Cid")
    ids = {name: hidden(party.see(name), "/kill/confirm", "kill_id") for name in ("Ana", "Cid")}
    barrier = threading.Barrier(2)
    codes = []

    def confirm(name):
        barrier.wait()
        response = party.post(party.phones[name], "/kill/confirm", kill_id=ids[name])
        codes.append(response.status_code)

    threads = [threading.Thread(target=confirm, args=(name,)) for name in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200, 200]
    assert game_status(party.conn) == "finished"
    assert sum(p["status"] == "alive" for p in players(party.conn).values()) == 1


def test_game_resumes_after_a_restart(game, config):
    declare(game, "Ana")
    press(game, "Bob", "/kill/confirm", "kill_id")
    declare(game, "Cid")
    before = {name: game.see(name) for name in NAMES}
    hub = game.see_hub()

    restarted = create_app(config)  # nouvelle application, mêmes fichiers sur le disque
    for name in NAMES:
        phone = restarted.test_client()
        phone.set_cookie("killer_player", game.phones[name].get_cookie("killer_player").value)
        assert phone.get("/").text == before[name]
        game.phones[name] = phone
    assert restarted.test_client().get("/hub").text == hub
    assert "Tu es mort" in press(game, "Dan", "/kill/confirm", "kill_id")


# --- Reconnexion ---------------------------------------------------------------------------


def test_reconnect_link(game):
    engine.create_reconnect(game.conn, players(game.conn)["Ana"]["id"])
    link = "/r/" + players(game.conn)["Ana"]["reconnect_token"]
    phone = game.app.test_client()
    for _ in range(2):  # le GET ne consomme pas le lien
        preview = phone.get(link)
        assert preview.status_code == 200 and "Ana" in preview.text
        assert "Bob" not in preview.text and mission_text(game.conn, "Ana") not in preview.text

    assert phone.post(link).status_code == 303
    assert "Ana, tu es en chasse" in phone.get("/").text
    assert "demande un lien de reconnexion" in game.see("Ana"), "l'ancien téléphone est coupé"
    for response in (game.app.test_client().get(link), game.app.test_client().post(link)):
        assert response.status_code == 410 and "déjà servi" in response.text
