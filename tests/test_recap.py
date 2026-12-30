"""Le récit de fin de partie : complet une fois la partie finie, inaccessible avant."""

import re

import pytest

import engine
from helpers import MISSIONS, FixedOrder, Table, game_status, kills, players

NAMES = ["Ana", "Bob", "Cid", "Dan", "Eve"]  # chacun cible le suivant


@pytest.fixture
def game(party):
    party.join(*NAMES)
    engine.start_game(party.conn, MISSIONS, FixedOrder())
    party.admin = party.app.test_client()
    party.admin.post("/admin/login", data={"pin": "4321"})
    return party


def declare(game, killer):
    who = players(game.conn)[killer]
    engine.declare_kill(game.conn, who["id"], who["target_id"])
    return kills(game.conn)[-1]["id"]


def undo(game):
    engine.undo_last(game.conn, engine.admin_view(game.conn)["undo"]["id"])


def story(conn):
    return [(e["kind"], e["killer"], e["victim"]) for e in engine.recap(conn)["events"]]


def saved(config):
    return sorted((config.data_dir / "recaps").glob("*"))


def test_every_action_is_in_the_story(conn):
    table = Table(conn, NAMES)
    engine.cancel_kill(conn, table.declare("Ana"), table.id("Ana"))
    engine.cancel_kill(conn, table.declare("Ana"))
    kill = table.declare("Ana")
    table.declare("Bob")
    for _ in range(2):  # un double clic ne se raconte pas deux fois
        engine.contest_kill(conn, kill, table.id("Bob"))
    engine.confirm_kill(conn, kill, table.id("Bob"))
    table.undo()
    engine.confirm_kill(conn, table.declare("Ana"))
    table.remove("Dan")
    engine.end_game(conn)

    recap = engine.recap(conn)
    assert [(d["killer"], d["victim"], d["mission"]) for d in recap["deal"]] == [
        (name, NAMES[(i + 1) % 5], MISSIONS[i]) for i, name in enumerate(NAMES)
    ]
    assert story(conn) == [
        ("start", None, None),
        ("declare", "Ana", "Bob"), ("withdraw", "Ana", "Bob"),
        ("declare", "Ana", "Bob"), ("overrule", "Ana", "Bob"),
        ("declare", "Ana", "Bob"), ("declare", "Bob", "Cid"),
        ("contest", "Ana", "Bob"), ("confirm", "Ana", "Bob"),
        ("void", "Bob", "Cid"), ("inherit", "Ana", "Cid"),
        ("undo", None, None),
        ("declare", "Ana", "Bob"), ("validate", "Ana", "Bob"), ("inherit", "Ana", "Cid"),
        ("remove", None, "Dan"), ("inherit", "Cid", "Eve"),
        ("end", None, None),
    ]
    # Le meurtre annulé ne compte qu'une fois refait, et le départ est à sa place.
    assert [(e["killer"], e["victim"]) for e in recap["results"]["timeline"]] == [
        ("Ana", "Bob"), (None, "Dan")
    ]


def test_a_refused_action_is_not_told(conn):
    table = Table(conn, NAMES)
    with pytest.raises(engine.GameError):
        engine.declare_kill(conn, table.id("Ana"), table.id("Eve"))
    engine.end_game(conn)
    assert [kind for kind, _, _ in story(conn)] == ["start", "end"]


def test_the_story_stays_closed_until_the_end(game, config):
    """Y compris quand la fin de partie vient d'être annulée."""
    declare(game, "Ana")
    engine.confirm_kill(game.conn, declare(game, "Cid"))

    def refused():
        for client in (game.hub, game.admin, game.phones["Ana"]):
            for url in ("/recap", "/recap?download"):
                response = client.get(url)
                assert response.status_code == 403 and "à la fin de la partie" in response.text
                assert not any(secret in response.text for secret in NAMES + MISSIONS)

    refused()
    game.post(game.admin, "/admin/end")
    assert game.hub.get("/recap").status_code == 200
    undo(game)
    refused()
    assert saved(config) == [], "aucun fichier ne doit trahir une partie qui peut reprendre"


def test_the_document_stands_alone(party):
    game = party
    game.join(*NAMES)
    engine.set_photo(game.conn, players(game.conn)["Ana"]["id"], b"\xff\xd8\xff photo")
    engine.start_game(game.conn, MISSIONS, FixedOrder())
    engine.confirm_kill(game.conn, declare(game, "Ana"))
    engine.end_game(game.conn)
    response = game.phones["Bob"].get("/recap")
    assert all(name in response.text for name in NAMES)
    assert all(mission in response.text for mission in MISSIONS[:5])
    assert "data:image/jpeg;base64," in response.text
    assert not re.search(r'(?:src|href)="(?!data:)', response.text) and "http" not in response.text
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    download = game.hub.get("/recap?download").headers["Content-Disposition"]
    assert re.search(r'filename="killer-[\dhms-]+\.html"', download)


def test_names_and_missions_are_escaped(party, config):
    party.join("<b>Ana", "Bob", "Cid")
    engine.start_game(party.conn, ["<i>un", "<i>deux", "<i>trois"], FixedOrder())
    engine.confirm_kill(party.conn, declare(party, "<b>Ana"))
    undo(party)
    engine.end_game(party.conn)
    html = party.hub.get("/recap").text
    assert "<b>Ana" not in html and "<i>" not in html and "&lt;b&gt;Ana" in html


@pytest.mark.parametrize("keep", ["0", "1"])
def test_a_new_game_saves_the_story_then_empties_the_database(game, config, keep):
    engine.confirm_kill(game.conn, declare(game, "Ana"))
    game.post(game.admin, "/admin/end")
    expected = game.hub.get("/recap").text
    game.post(game.admin, "/admin/new", keep=keep)

    [path] = saved(config)
    assert path.read_text(encoding="utf-8") == expected
    for table in ("events", "kills", "missions", "snapshots"):
        assert game.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert list(players(game.conn)) == (NAMES if keep == "1" else [])


def test_nothing_is_erased_if_the_story_cannot_be_saved(game, config):
    game.post(game.admin, "/admin/end")
    (config.data_dir / "recaps").write_text("pas un dossier")
    html = game.post(game.admin, "/admin/new", keep="0").text
    assert "Petit souci technique" in html
    assert game_status(game.conn) == "finished" and list(players(game.conn)) == NAMES


def test_the_end_links_to_the_story(game):
    assert "/recap" not in game.see("Ana") + game.admin.get("/admin").text
    engine.end_game(game.conn)
    assert 'href="/recap"' in game.see("Ana") and 'href="/recap"' in game.admin.get("/admin").text


def test_clearing_the_lobby(party):
    admin = party.app.test_client()
    admin.post("/admin/login", data={"pin": "4321"})
    assert "Vider le lobby" not in admin.get("/admin").text
    party.join("Ana", "Bob", "Cid")
    engine.set_photo(party.conn, players(party.conn)["Ana"]["id"], b"\xff\xd8\xff photo")
    assert "Vider le lobby" in admin.get("/admin").text
    party.post(admin, "/admin/clear")
    assert players(party.conn) == {} and "Rejoindre" in party.see("Ana")
    assert party.conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 0

    party.join("Ana", "Bob", "Cid")
    party.post(admin, "/admin/start")
    party.post(admin, "/admin/clear")  # page périmée : la partie a commencé
    assert len(players(party.conn)) == 3


def test_an_existing_database_gets_the_journal(conn):
    for name in NAMES:
        engine.join(conn, name)
    conn.execute("DROP TABLE events")  # comme une base créée par la version précédente
    engine.init_db(conn)
    engine.start_game(conn, MISSIONS)
    engine.end_game(conn)
    assert [kind for kind, _, _ in story(conn)] == ["start", "end"]
