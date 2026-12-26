"""Inscription, sessions, hub et polling."""

import re

import engine
from app import create_app
from helpers import MISSIONS, players


def fingerprint(html):
    return re.search(r"fp=([0-9a-f]+)", html).group(1)


def test_join_then_lobby(party):
    phone = party.app.test_client()
    assert 'name="name"' in phone.get("/").text
    response = party.post(phone, "/join", name=" Zoé ")
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Max-Age=172800" in cookie
    assert "Secure" not in cookie
    assert "Tu es inscrit, <strong>Zoé</strong>" in phone.get("/").text
    assert "1 joueur présent" in phone.get("/").text


def test_join_errors_are_shown_and_change_nothing(party):
    party.join("Zoé")
    phone = party.app.test_client()
    for name, message in [("zoe", "déjà pris"), ("", "Écris ton prénom"), ("x" * 21, "trop long")]:
        response = party.post(phone, "/join", name=name)
        assert response.status_code == 200 and message in response.text
        assert "Set-Cookie" not in response.headers
    assert list(players(party.conn)) == ["Zoé"]


def test_joining_twice_from_the_same_phone_is_refused(party):
    party.join("Zoé")
    response = party.post(party.phones["Zoé"], "/join", name="Zoé bis")
    assert "déjà inscrit" in response.text and "Tu es inscrit" in response.text
    assert list(players(party.conn)) == ["Zoé"]


def test_plain_form_without_htmx_is_redirected(party):
    phone = party.app.test_client()
    response = phone.post("/join", data={"name": "Zoé"})
    assert response.status_code == 303 and response.headers["Location"] == "/"
    assert "Tu es inscrit" in phone.get("/").text


def test_names_are_escaped_everywhere(party):
    party.join("<b>Zoé</b>")
    for html in (party.see("<b>Zoé</b>"), party.see_hub()):
        assert "<b>Zoé" not in html and "&lt;b&gt;Zoé" in html


def test_strangers_are_told_the_game_started(party):
    party.join("Ana", "Bob", "Cid")
    engine.start_game(party.conn, MISSIONS)
    stranger = party.app.test_client()
    assert "demande un lien de reconnexion" in stranger.get("/").text
    response = party.post(stranger, "/join", name="Dan")
    assert "déjà commencé" in response.text
    assert "Dan" not in players(party.conn)


def test_hub_lobby_shows_qr_url_and_sorted_names(party):
    party.join("Zoé", "élodie", "Bob")
    html = party.see_hub()
    assert "<svg" in html and "http://killer.test:8000/" in html
    assert re.findall(r'data-key="([^"]+)"', html) == ["Bob", "élodie", "Zoé"]


def test_polling_answers_204_until_something_changes(party):
    party.join("Ana")
    for client, url in [(party.phones["Ana"], "/player/poll"), (party.hub, "/hub/poll")]:
        first = client.get(url)
        assert first.status_code == 200
        same = client.get(f"{url}?fp={fingerprint(first.text)}")
        assert same.status_code == 204 and same.data == b""
    known = fingerprint(first.text)
    party.join("Bob")
    changed = party.hub.get(f"/hub/poll?fp={known}")
    assert changed.status_code == 200 and "Bob" in changed.text


def test_polling_does_not_disturb_someone_typing_their_name(party):
    stranger = party.app.test_client()
    known = fingerprint(stranger.get("/").text)
    party.join("Ana", "Bob")
    assert stranger.get(f"/player/poll?fp={known}").status_code == 204


def test_dynamic_pages_are_never_cached(party):
    party.join("Ana")
    for url in ("/", "/hub", "/player/poll", "/hub/poll", "/nulle-part"):
        assert party.phones["Ana"].get(url).headers["Cache-Control"] == "no-store"


def test_nothing_is_loaded_from_the_internet(party):
    """Aucune adresse externe dans les pages, et le navigateur a ordre de les refuser."""
    response = party.hub.get("/hub")
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    for html in (response.text, party.hub.get("/").text):
        links = re.findall(r'(?:src|href|hx-\w+|action)="([^"]+)"', html)
        assert links and all(link.startswith("/") or not link.startswith("http") for link in links)
    css = party.hub.get("/static/style.css").text
    assert "http" not in css and "@import" not in css


def test_session_survives_a_restart(party, config):
    party.join("Ana")
    token = party.phones["Ana"].get_cookie("killer_player").value
    phone = create_app(config).test_client()
    phone.set_cookie("killer_player", token)
    assert "Tu es inscrit, <strong>Ana</strong>" in phone.get("/").text
