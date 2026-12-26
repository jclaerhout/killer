"""Des centaines de parties jouées au hasard, y compris avec des actions absurdes."""

import random

import pytest

import engine
from helpers import MISSIONS, assert_invariant, game_status, kills, players, state

GAMES = 600
BATCHES = 12


def play_one_game(seed):
    rng = random.Random(seed)
    conn = engine.connect(":memory:")
    engine.init_db(conn)
    count = 3 + seed % 14  # de 3 à 16 joueurs
    for i in range(count):
        engine.join(conn, f"Joueur {i}")
    engine.start_game(conn, MISSIONS, rng)
    assert_invariant(conn)

    history = []  # états attendus après chaque annulation
    refused = accepted = 0

    for _ in range(rng.randint(20, 120)):
        everyone = list(players(conn).values())
        someone = rng.choice(everyone)
        all_kills = kills(conn)
        kill = rng.choice(all_kills) if all_kills else {"id": 1, "killer_id": 1, "victim_id": 1}
        undo = engine.admin_view(conn)["undo"]

        # (poids, enregistre un instantané ?, action) : on vise juste la plupart du temps,
        # mais on rejoue aussi des pages périmées et des identifiants qui n'ont rien à voir.
        actions = [
            (8, False, lambda: engine.declare_kill(conn, someone["id"], someone["target_id"])),
            (1, False, lambda: engine.declare_kill(
                conn, someone["id"], rng.choice(everyone)["id"])),
            (6, True, lambda: engine.confirm_kill(conn, kill["id"], kill["victim_id"])),
            (1, True, lambda: engine.confirm_kill(conn, kill["id"])),
            (1, True, lambda: engine.confirm_kill(conn, kill["id"], someone["id"])),
            (2, False, lambda: engine.contest_kill(conn, kill["id"], kill["victim_id"])),
            (1, False, lambda: engine.cancel_kill(conn, kill["id"], kill["killer_id"])),
            (1, False, lambda: engine.cancel_kill(conn, kill["id"])),
            (1, True, lambda: engine.remove_player(conn, someone["id"])),
            (0.1, True, lambda: engine.end_game(conn)),
        ]
        before = state(conn)
        before_kills = kills(conn)

        if undo and rng.random() < 0.12:
            engine.undo_last(conn, undo["id"])
            assert state(conn) == history.pop()
        else:
            _, snapshots, action = rng.choices(actions, [a[0] for a in actions])[0]
            try:
                action()
                accepted += 1
                if snapshots:
                    history.append(before)
            except engine.GameError:
                refused += 1
                assert state(conn) == before and kills(conn) == before_kills
        assert_invariant(conn)

    # On remonte toute la partie : on doit retomber exactement sur le départ.
    while history:
        engine.undo_last(conn, engine.admin_view(conn)["undo"]["id"])
        assert state(conn) == history.pop()
        assert_invariant(conn)
    assert game_status(conn) == "running"
    assert all(p["status"] == "alive" for p in players(conn).values())
    conn.close()
    return accepted, refused


@pytest.mark.parametrize("batch", range(BATCHES))
def test_random_games(batch):
    totals = [play_one_game(seed) for seed in range(batch, GAMES, BATCHES)]
    assert len(totals) == GAMES // BATCHES
    assert sum(t[0] for t in totals) > 500, "le test doit vraiment jouer"
    assert sum(t[1] for t in totals) > 100, "et vraiment tenter des actions refusées"
