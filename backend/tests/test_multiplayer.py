from pathlib import Path
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import main


def setup_state():
    main.rooms.clear()
    main.members.clear()
    main.games.clear()
    main.player_balances.clear()
    main.admin_demo_totals.update({"demo_points": 0, "wins": 0})
    main.subscribers.clear()
    main.pool = None


def test_create_room_and_join_by_code_starts_game():
    setup_state()
    with TestClient(main.app) as client:
        created = client.post("/api/rooms", json={
            "title": "Private table", "mode": "classic",
            "max_players": 2, "player_id": "player_host_001",
            "player_name": "Host"
        })
        assert created.status_code == 200
        room = created.json()["room"]
        assert len(room["id"]) == 8

        joined = client.post(f"/api/rooms/{room['id'].lower()}/join", json={
            "player_id": "player_guest_002", "player_name": "Guest"
        })
        assert joined.status_code == 200
        assert joined.json()["room"]["status"] == "Игра"
        assert joined.json()["game"]["status"] == "playing"
        assert len(joined.json()["game"]["players"]) == 2

        host_view = client.get(
            f"/api/rooms/{room['id']}/game",
            params={"player_id": "player_host_001"},
        )
        assert host_view.status_code == 200
        assert len(host_view.json()["game"]["players"]) == 2


def test_old_waiting_room_does_not_block_new_room_or_friend_join():
    setup_state()
    with TestClient(main.app) as client:
        host = client.post("/api/rooms", json={
            "player_id": "player_host_001", "player_name": "Host"
        }).json()["room"]
        guest_old_room = client.post("/api/rooms", json={
            "player_id": "player_guest_002", "player_name": "Guest"
        }).json()["room"]

        joined = client.post(f"/api/rooms/{host['id']}/join", json={
            "player_id": "player_guest_002", "player_name": "Guest"
        })
        assert joined.status_code == 200
        assert main.rooms[guest_old_room["id"]]["status"] == "Завершена"
        assert joined.json()["game"]["status"] == "playing"


def test_player_cannot_create_another_room_during_live_game():
    setup_state()
    with TestClient(main.app) as client:
        host = client.post("/api/rooms", json={
            "player_id": "player_host_001", "player_name": "Host"
        }).json()["room"]
        client.post(f"/api/rooms/{host['id']}/join", json={
            "player_id": "player_guest_002", "player_name": "Guest"
        })
        response = client.post("/api/rooms", json={
            "player_id": "player_host_001", "player_name": "Host"
        })
        assert response.status_code == 409


def test_game_uses_36_unique_cards_and_completes_turns():
    setup_state()
    deck = main.new_deck()
    assert len(deck) == 36
    assert len(set(deck)) == 36

    with TestClient(main.app) as client:
        host = client.post("/api/rooms", json={
            "player_id": "player_host_001", "player_name": "Host"
        }).json()["room"]
        client.post(f"/api/rooms/{host['id']}/join", json={
            "player_id": "player_guest_002", "player_name": "Guest"
        })
        state = main.games[host["id"]]
        first, second = state["order"]

        first_turn = client.post(f"/api/rooms/{host['id']}/action", json={
            "player_id": first, "action": "stand"
        })
        assert first_turn.status_code == 200
        assert first_turn.json()["game"]["your_turn"] is False

        final_turn = client.post(f"/api/rooms/{host['id']}/action", json={
            "player_id": second, "action": "stand"
        })
        assert final_turn.status_code == 200
        assert final_turn.json()["game"]["status"] == "finished"
