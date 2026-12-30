import pytest

import engine
from engine import GameError
from helpers import (
    MISSIONS, Table, assert_invariant, game_status, kills, mission_text, players, state,
)

ABCD = ["Ana", "Bob", "Cid", "Dan"]


# --- Inscription ----------------------------------------------------------------


def test_name_is_cleaned(conn):
    engine.join(conn, "  Jean   Paul ")
    assert list(players(conn)) == ["Jean Paul"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 21, "a\x00b", "\u0301", "\u200b"])
def test_bad_names_are_refused(conn, name):
    with pytest.raises(GameError):
        engine.join(conn, name)
    assert players(conn) == {}


def test_twenty_characters_are_accepted(conn):
    engine.join(conn, "é" * 20)
    assert list(players(conn)) == ["é" * 20]


@pytest.mark.parametrize("twin", ["zoe", "ZOÉ", "  Zoë ", "Zoe\u0301"])
def test_duplicates_ignore_case_and_accents(conn, twin):
    engine.join(conn, "Zoé")
    with pytest.raises(GameError, match="déjà pris"):
        engine.join(conn, twin)


def test_nobody_joins_after_the_start(conn):
    Table(conn, ABCD)
    with pytest.raises(GameError, match="déjà commencé"):
        engine.join(conn, "Eve")


def test_kick_from_lobby(conn):
    for name in ABCD:
        engine.join(conn, name)
    bob = players(conn)["Bob"]["id"]
    engine.kick_from_lobby(conn, bob)
    assert "Bob" not in players(conn)
    with pytest.raises(GameError):
        engine.kick_from_lobby(conn, bob)


def test_kick_from_stale_lobby_page_does_nothing_once_started(conn):
    table = Table(conn, ABCD)
    before = state(conn)
    with pytest.raises(GameError):
        engine.kick_from_lobby(conn, table.id("Bob"))
    assert state(conn) == before


# --- Démarrage --------------------------------------------------------------------


def test_start_builds_one_loop_with_unique_missions(conn):
    for name in ABCD:
        engine.join(conn, name)
    engine.start_game(conn, MISSIONS)
    assert game_status(conn) == "running"
    assert_invariant(conn)


def test_start_is_random(conn):
    for name in ABCD + ["Eve", "Fay", "Gus", "Hal"]:
        engine.join(conn, name)
    loops = set()
    for _ in range(10):
        engine.start_game(conn, MISSIONS)
        loops.add(tuple(p["target_id"] for p in players(conn).values()))
        engine.end_game(conn)
        engine.new_game(conn, keep_players=True)
    assert len(loops) > 1


def test_start_needs_three_players(conn):
    engine.join(conn, "Ana")
    engine.join(conn, "Bob")
    with pytest.raises(GameError, match="au moins 3"):
        engine.start_game(conn, MISSIONS)
    assert game_status(conn) == "lobby"


def test_start_needs_enough_missions(conn):
    for name in ABCD:
        engine.join(conn, name)
    with pytest.raises(GameError, match="Pas assez de missions"):
        engine.start_game(conn, MISSIONS[:3])
    assert game_status(conn) == "lobby"


def test_start_twice_changes_nothing(conn):
    Table(conn, ABCD)
    before = state(conn)
    with pytest.raises(GameError, match="déjà en cours"):
        engine.start_game(conn, MISSIONS)
    assert state(conn) == before


def test_missions_file(tmp_path):
    path = tmp_path / "missions.txt"
    path.write_text("# titre\n\n  une \ndeux\nune\n!\n! trois\n!quatre\ntrois\n", encoding="utf-8")
    assert engine.load_missions(path) == (["trois", "quatre"], ["une", "deux"])
    with pytest.raises(GameError):
        engine.load_missions(tmp_path / "absent.txt")


@pytest.mark.parametrize("count", [3, 11, 12, 16])
def test_priority_missions_are_always_used_first(conn, count):
    priority, others = MISSIONS[:11], MISSIONS[11:25]
    for i in range(count):
        engine.join(conn, f"Joueur {i}")
    holders = set()
    for _ in range(8):
        engine.start_game(conn, others, priority=priority)
        assert_invariant(conn)
        dealt = [m["text"] for m in conn.execute("SELECT text FROM missions ORDER BY id")]
        assert len(set(dealt)) == count
        assert len(set(dealt) & set(priority)) == min(count, 11)
        holders.add(tuple(dealt))
        engine.end_game(conn)
        engine.new_game(conn, keep_players=True)
    assert len(holders) > 1, "qui reçoit quelle mission doit rester imprévisible"


def test_priority_missions_count_as_available(conn):
    for name in ABCD:
        engine.join(conn, name)
    with pytest.raises(GameError, match="3 pour 4"):
        engine.start_game(conn, MISSIONS[:1], priority=MISSIONS[1:3])
    engine.start_game(conn, MISSIONS[:2], priority=MISSIONS[2:4])
    assert_invariant(conn)


# --- Élimination et héritage --------------------------------------------------------


def test_killer_inherits_target_and_mission(conn):
    table = Table(conn, ABCD)
    inherited = mission_text(conn, "Bob")
    kill_id = table.declare("Ana", "Bob")
    assert table.alive() == ABCD, "déclarer ne tue personne"
    engine.confirm_kill(conn, kill_id, table.id("Bob"))

    assert table.alive() == ["Ana", "Cid", "Dan"]
    assert table.target("Ana") == "Cid"
    assert mission_text(conn, "Ana") == inherited
    assert_invariant(conn)


def test_full_game_until_last_survivor(conn):
    table = Table(conn, ABCD)
    assert [table.kill("Ana") for _ in range(3)] == ["Bob", "Cid", "Dan"]
    assert game_status(conn) == "finished"
    results = engine.hub_view(conn)["results"]
    assert [p["name"] for p in results["survivors"]] == ["Ana"]
    assert results["best_killers"] == ["Ana"] and results["best_score"] == 3
    assert [k["victim"] for k in results["timeline"]] == ["Bob", "Cid", "Dan"]


def test_best_killers_can_tie_and_be_dead(conn):
    table = Table(conn, ABCD + ["Eve"])
    table.kill("Ana")  # Ana : 1
    table.kill("Cid")  # Cid : 1, il élimine Dan
    table.kill("Eve")  # Eve élimine Ana : 1
    engine.end_game(conn)
    results = engine.hub_view(conn)["results"]
    assert results["best_killers"] == ["Cid", "Eve", "Ana"]
    assert [p["rank"] for p in results["ranking"]] == [1, 1, 1, 4, 4]


def test_only_one_open_kill_per_killer(conn):
    table = Table(conn, ABCD)
    table.declare("Ana")
    with pytest.raises(GameError, match="déjà enregistrée"):
        table.declare("Ana")
    assert len(kills(conn)) == 1


def test_declaring_a_stale_target_is_refused(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    with pytest.raises(GameError, match="cible a changé"):
        table.declare("Ana", "Bob")
    assert len(kills(conn)) == 1


def test_the_dead_cannot_declare(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    with pytest.raises(GameError, match="plus en jeu"):
        engine.declare_kill(conn, table.id("Bob"), table.id("Cid"))


def test_confirming_twice_has_one_effect(conn):
    table = Table(conn, ABCD)
    kill_id = table.declare("Ana")
    engine.confirm_kill(conn, kill_id, table.id("Bob"))
    before = state(conn)
    with pytest.raises(GameError, match="déjà confirmé"):
        engine.confirm_kill(conn, kill_id, table.id("Bob"))
    assert state(conn) == before


def test_only_the_victim_can_answer(conn):
    table = Table(conn, ABCD)
    kill_id = table.declare("Ana")
    for action in (engine.confirm_kill, engine.contest_kill):
        with pytest.raises(GameError, match="ne te concerne pas"):
            action(conn, kill_id, table.id("Cid"))
    with pytest.raises(GameError, match="pas la tienne"):
        engine.cancel_kill(conn, kill_id, table.id("Bob"))
    assert kills(conn)[0]["status"] == "pending"


def test_unknown_kill(conn):
    Table(conn, ABCD)
    with pytest.raises(GameError, match="n'existe pas"):
        engine.confirm_kill(conn, 999)


# --- Contestation -----------------------------------------------------------------


def test_contested_then_confirmed(conn):
    table = Table(conn, ABCD)
    kill_id = table.declare("Ana")
    engine.contest_kill(conn, kill_id, table.id("Bob"))
    assert kills(conn)[0]["status"] == "contested"
    assert "Bob" in table.alive()
    engine.confirm_kill(conn, kill_id, table.id("Bob"))
    assert "Bob" not in table.alive()


def test_contested_then_cancelled_by_killer_who_can_declare_again(conn):
    table = Table(conn, ABCD)
    kill_id = table.declare("Ana")
    engine.contest_kill(conn, kill_id, table.id("Bob"))
    engine.cancel_kill(conn, kill_id, table.id("Ana"))
    with pytest.raises(GameError, match="déjà été annulée"):
        engine.confirm_kill(conn, kill_id, table.id("Bob"))
    assert table.kill("Ana") == "Bob"


def test_admin_settles_without_naming_anyone(conn):
    table = Table(conn, ABCD)
    engine.confirm_kill(conn, table.declare("Ana"))
    assert "Bob" not in table.alive()
    engine.cancel_kill(conn, table.declare("Ana"))
    assert "Cid" in table.alive()


# --- Déclarations croisées et deux survivants ------------------------------------------


def test_crossed_declarations_victim_dies_first(conn):
    """A déclare B, B déclare C : si B meurt d'abord, son meurtre est annulé."""
    table = Table(conn, ABCD)
    a_kills_b = table.declare("Ana")
    b_kills_c = table.declare("Bob")
    engine.confirm_kill(conn, a_kills_b, table.id("Bob"))
    assert [k["status"] for k in kills(conn)] == ["confirmed", "cancelled"]
    with pytest.raises(GameError):
        engine.confirm_kill(conn, b_kills_c, table.id("Cid"))
    assert table.target("Ana") == "Cid"
    assert_invariant(conn)


def test_crossed_declarations_other_order(conn):
    """A déclare B, B déclare C : si C meurt d'abord, les deux meurtres comptent."""
    table = Table(conn, ABCD)
    a_kills_b = table.declare("Ana")
    b_kills_c = table.declare("Bob")
    engine.confirm_kill(conn, b_kills_c, table.id("Cid"))
    engine.confirm_kill(conn, a_kills_b, table.id("Bob"))
    assert table.alive() == ["Ana", "Dan"]
    assert table.target("Ana") == "Dan"
    assert_invariant(conn)


@pytest.mark.parametrize("winner, loser", [("Ana", "Dan"), ("Dan", "Ana")])
def test_two_survivors_first_confirmation_wins(conn, winner, loser):
    table = Table(conn, ABCD)
    table.kill("Ana")
    table.kill("Ana")
    declared = {"Ana": table.declare("Ana"), "Dan": table.declare("Dan")}
    engine.confirm_kill(conn, declared[winner], table.id(loser))
    assert game_status(conn) == "finished"
    assert table.alive() == [winner]
    with pytest.raises(GameError, match="terminée"):
        engine.confirm_kill(conn, declared[loser], table.id(winner))
    assert table.alive() == [winner]


# --- Retrait -------------------------------------------------------------------------


def test_removal_keeps_hunters_own_mission(conn):
    table = Table(conn, ABCD)
    own = mission_text(conn, "Ana")
    table.remove("Bob")
    assert table.target("Ana") == "Cid"
    assert mission_text(conn, "Ana") == own
    assert players(conn)["Bob"]["status"] == "removed"
    assert kills(conn) == [], "un retrait n'est pas un meurtre"


def test_removal_cancels_open_kills_on_both_sides(conn):
    table = Table(conn, ABCD)
    table.declare("Ana")
    table.declare("Bob")
    table.declare("Cid")
    table.remove("Bob")
    assert [k["status"] for k in kills(conn)] == ["cancelled", "cancelled", "pending"]


def test_removal_can_end_the_game(conn):
    table = Table(conn, ABCD[:3])
    table.remove("Ana")
    table.remove("Bob")
    assert game_status(conn) == "finished"
    results = engine.hub_view(conn)["results"]
    assert [p["name"] for p in results["survivors"]] == ["Cid"]
    assert results["best_killers"] == []


def test_removal_twice_or_of_the_dead_is_refused(conn):
    table = Table(conn, ABCD)
    table.remove("Bob")
    table.kill("Ana")
    before = state(conn)
    for name in ("Bob", "Cid"):
        with pytest.raises(GameError, match="déjà plus en jeu"):
            table.remove(name)
    assert state(conn) == before


# --- Annulation -----------------------------------------------------------------------


def test_undo_restores_everything_several_times(conn):
    table = Table(conn, ABCD)
    history = [state(conn)]
    table.kill("Ana")
    history.append(state(conn))
    table.remove("Cid")
    history.append(state(conn))
    table.kill("Dan")
    assert game_status(conn) == "finished"

    while history:
        table.undo()
        assert state(conn) == history.pop()
    assert game_status(conn) == "running"
    assert table.alive() == ABCD
    assert engine.admin_view(conn)["undo"] is None
    assert [k["status"] for k in kills(conn)] == ["undone", "undone"]
    with pytest.raises(GameError, match="rien à annuler"):
        engine.undo_last(conn, 1)


def test_undo_cancels_open_kills(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    table.declare("Dan")
    table.undo()
    assert [k["status"] for k in kills(conn)] == ["undone", "cancelled"]
    assert table.target("Ana") == "Bob"


def test_double_click_on_undo_only_undoes_once(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    middle = state(conn)
    table.kill("Ana")
    shown = engine.admin_view(conn)["undo"]["id"]
    engine.undo_last(conn, shown)
    with pytest.raises(GameError, match="plus le dernier"):
        engine.undo_last(conn, shown)
    assert state(conn) == middle


def test_undo_then_play_again(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    table.undo()
    assert table.kill("Bob") == "Cid"
    assert table.kill("Ana") == "Bob"
    assert [k["status"] for k in kills(conn)] == ["undone", "confirmed", "confirmed"]


# --- Fin manuelle et nouvelle partie ------------------------------------------------------


def test_manual_end_ranks_survivors_by_kills(conn):
    table = Table(conn, ABCD + ["Eve"])
    table.kill("Dan")
    table.declare("Ana")
    engine.end_game(conn)
    assert_invariant(conn)
    results = engine.hub_view(conn)["results"]
    assert results["end_reason"] == "manual"
    assert [p["name"] for p in results["survivors"]] == ["Dan", "Ana", "Bob", "Cid"]
    assert kills(conn)[-1]["status"] == "cancelled"
    with pytest.raises(GameError, match="terminée"):
        engine.end_game(conn)


def test_manual_end_can_be_undone(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    before = state(conn)
    engine.end_game(conn)
    table.undo()
    assert state(conn) == before


def test_new_game_keeping_players(conn):
    table = Table(conn, ABCD + ["Eve"])
    table.kill("Ana")
    table.remove("Cid")
    with pytest.raises(GameError):
        engine.new_game(conn, keep_players=True)
    engine.end_game(conn)
    engine.new_game(conn, keep_players=True)
    assert game_status(conn) == "lobby"
    assert list(players(conn)) == ["Ana", "Bob", "Dan", "Eve"]
    engine.start_game(conn, MISSIONS)
    assert_invariant(conn)


def test_new_game_from_scratch(conn):
    Table(conn, ABCD)
    engine.end_game(conn)
    engine.new_game(conn, keep_players=False)
    assert players(conn) == {}
    assert engine.admin_view(conn)["undo"] is None


# --- Reconnexion ----------------------------------------------------------------------------


def test_reconnect_link_works_once_and_kills_the_old_session(conn):
    old = engine.join(conn, "Ana")
    ana = players(conn)["Ana"]["id"]
    engine.create_reconnect(conn, ana)
    link = players(conn)["Ana"]["reconnect_token"]
    assert engine.reconnect_name(conn, link) == "Ana"

    new = engine.use_reconnect(conn, link)
    assert engine.player_id_from_session(conn, new) == ana
    assert engine.player_id_from_session(conn, old) is None
    with pytest.raises(GameError, match="déjà servi"):
        engine.use_reconnect(conn, link)


def test_undo_does_not_bring_back_an_old_session(conn):
    table = Table(conn, ABCD)
    table.kill("Ana")
    engine.create_reconnect(conn, table.id("Bob"))
    new = engine.use_reconnect(conn, players(conn)["Bob"]["reconnect_token"])
    table.undo()
    assert engine.player_view(conn, new)["screen"] == "playing"


# --- Sécurité : une incohérence ne peut pas être enregistrée -----------------------------------


def test_broken_state_is_rolled_back(conn):
    table = Table(conn, ABCD)
    before = state(conn)
    with pytest.raises(engine.InvariantError):
        with engine.transaction(conn):
            conn.execute(
                "UPDATE players SET target_id = ? WHERE id = ?",
                (table.id("Ana"), table.id("Bob")),
            )
    assert state(conn) == before
