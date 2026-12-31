"""Inscription, sessions, hub et polling."""

import re
from dataclasses import replace

import app as web
import config as configuration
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
    assert "<svg" in html and "killer.test:8000" in html
    assert re.findall(r'data-key="([^"]+)"', html) == ["Bob", "élodie", "Zoé"]


def test_hub_lobby_explains_how_to_join(party):
    html = party.see_hub()
    assert html.index("Connecte-toi au Wi-Fi") < html.index("Nouvel An 2027") < html.index("Entre dans la partie")
    assert html.count("<svg") == 2


def test_hub_shows_the_rules_only_before_the_game(party):
    party.join("Ana", "Bob", "Cid")
    assert "Les règles" in party.see_hub()
    engine.start_game(party.conn, MISSIONS)
    assert "Les règles" not in party.see_hub()
    engine.end_game(party.conn)
    assert "Les règles" not in party.see_hub()


def test_hub_runs_on_a_2021_tv(party):
    """Chromium 76 : une seule expression trop récente, et le hub ne se met plus à jour."""
    for name in ("htmx.min.js", "app.js", "sound.js"):
        script = party.hub.get(f"/static/{name}").text
        assert not re.search(r"\?\.[a-zA-Z_$\[(]|\?\?", script), name
    css = re.sub(r"/\*.*?\*/", "", party.hub.get("/static/style.css").text, flags=re.S)
    assert not re.search(r"clamp\(|\bmin\(|\bmax\(|\binset:", css)


def test_hub_tells_sound_js_what_just_happened(party):
    """sound.js compare ces deux valeurs d'un écran à l'autre : statut et nombre de morts."""
    def state():
        return re.search(r'data-status="(\w+)" data-deaths="(\d+)"', party.see_hub()).groups()

    party.join("Ana", "Bob", "Cid")
    assert state() == ("lobby", "0")
    engine.start_game(party.conn, MISSIONS)
    assert state() == ("running", "0")
    for deaths, expected in ((1, "running"), (2, "finished")):
        killer = next(p for p in players(party.conn).values() if p["status"] == "alive")
        engine.declare_kill(party.conn, killer["id"], killer["target_id"])
        assert state() == ("running", str(deaths - 1))  # déclaré, pas confirmé : rien à entendre
        kill = party.conn.execute("SELECT MAX(id) FROM kills").fetchone()[0]
        engine.confirm_kill(party.conn, kill)
        assert state() == (expected, str(deaths))
    engine.undo_last(party.conn, engine.admin_view(party.conn)["undo"]["id"])
    assert state() == ("running", "1")


def test_sounds_are_only_for_the_hub(party):
    party.join("Ana")
    assert "sound.js" in party.see_hub() and "sound.js" not in party.see("Ana")
    for name in ("start", "kill", "end"):
        response = party.hub.get(f"/static/sounds/{name}.mp3")
        assert response.status_code == 200 and response.mimetype == "audio/mpeg"


def test_wifi_qr_holds_the_network_and_its_password(config, monkeypatch):
    seen = []
    monkeypatch.setattr(web, "qr_code", lambda text: seen.append(text) or "")
    create_app(config).test_client().get("/hub")
    create_app(replace(config, wifi_password="")).test_client().get("/hub")
    assert "WIFI:T:WPA;S:Nouvel An 2027;P:motdepasse-wifi;;" in seen
    assert "WIFI:S:Nouvel An 2027;;" in [re.sub("T:nopass;", "", text) for text in seen]


def test_wifi_password_is_only_shown_in_the_lobby(party):
    party.join("Ana", "Bob", "Cid")
    assert "motdepasse-wifi" in party.see_hub()
    engine.start_game(party.conn, MISSIONS)
    assert "motdepasse-wifi" not in party.see_hub()


def test_qr_follows_the_ip_of_the_chosen_interface(config, monkeypatch):
    """Le DHCP peut donner une autre adresse en pleine soirée : le hub suit sans relance."""
    ips = {"cable0": "192.168.1.62"}
    monkeypatch.setattr(configuration, "interface_ip", ips.get)
    monkeypatch.setattr(configuration, "local_ip", lambda: "192.168.1.60")
    hub = create_app(replace(config, forced_url="", interface="cable0")).test_client()

    first = hub.get("/hub").text
    assert "192.168.1.62:8000" in first
    known = fingerprint(first)
    assert hub.get(f"/hub/poll?fp={known}").status_code == 204

    ips["cable0"] = "192.168.1.99"
    changed = hub.get(f"/hub/poll?fp={known}")
    assert changed.status_code == 200 and "192.168.1.99:8000" in changed.text

    del ips["cable0"]  # câble débranché : on se rabat sur la route par défaut
    assert "192.168.1.60:8000" in hub.get("/hub").text


def test_interface_ip_asks_the_system():
    assert configuration.interface_ip("lo") == "127.0.0.1"
    assert configuration.interface_ip("absente0") is None
    assert configuration.interface_ip("") is None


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
