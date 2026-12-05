from __future__ import annotations

import json
import os
import random
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import asyncpg
from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

DATABASE_URL = os.getenv("DATABASE_URL")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
pool: asyncpg.Pool | None = None
rooms: dict[str, dict] = {}
members: dict[str, list[dict]] = {}
games: dict[str, dict] = {}
player_balances: dict[str, int] = {}
admin_demo_totals = {"demo_points": 0, "wins": 0}
subscribers: set[WebSocket] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    if DATABASE_URL:
        pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
        async with pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS game_rooms (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, mode TEXT NOT NULL,
                    players INTEGER NOT NULL DEFAULT 1, max_players INTEGER NOT NULL DEFAULT 2,
                    status TEXT NOT NULL DEFAULT 'Ожидание', created_at TIMESTAMPTZ NOT NULL
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS game_room_members (
                    room_id TEXT NOT NULL REFERENCES game_rooms(id) ON DELETE CASCADE,
                    player_id TEXT NOT NULL, player_name TEXT NOT NULL,
                    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (room_id, player_id)
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS game_room_games (
                    room_id TEXT PRIMARY KEY REFERENCES game_rooms(id) ON DELETE CASCADE,
                    state JSONB NOT NULL
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS player_balances (
                    player_id TEXT PRIMARY KEY,
                    balance BIGINT NOT NULL DEFAULT 1000 CHECK (balance >= 0),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS alaska_admin_demo_stats (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    demo_points BIGINT NOT NULL DEFAULT 0,
                    wins BIGINT NOT NULL DEFAULT 0
                )
            """)
            await conn.execute("INSERT INTO alaska_admin_demo_stats(id) VALUES(1) ON CONFLICT DO NOTHING")
    yield
    if pool:
        await pool.close()
        pool = None


app = FastAPI(title="ALASKA 21 API", version="0.3.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])


class RoomCreate(BaseModel):
    title: str = Field(default="Новая комната", max_length=40)
    mode: str = Field(default="classic", max_length=20)
    max_players: int = Field(default=2, ge=2, le=2)
    player_id: str = Field(min_length=8, max_length=80)
    player_name: str = Field(default="Игрок", min_length=1, max_length=30)


class JoinRoom(BaseModel):
    player_id: str = Field(min_length=8, max_length=80)
    player_name: str = Field(default="Игрок", min_length=1, max_length=30)


class GameAction(BaseModel):
    player_id: str = Field(min_length=8, max_length=80)
    action: str


class RematchRequest(BaseModel):
    player_id: str = Field(min_length=8, max_length=80)


def room_dict(row) -> dict:
    created_at = row["created_at"]
    return {"id": row["id"], "title": row["title"], "mode": row["mode"],
            "players": row["players"], "max_players": row["max_players"],
            "status": row["status"],
            "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)}


async def get_rooms() -> list[dict]:
    if pool:
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT id,title,mode,players,max_players,status,created_at "
                                    "FROM game_rooms WHERE status='Ожидание' ORDER BY created_at DESC")
        return [room_dict(row) for row in rows]
    return [r for r in rooms.values() if r["status"] == "Ожидание"]


def new_deck() -> list[str]:
    # 36-card deck: six through ace in all four suits.
    deck = [f"{rank}{suit}" for suit in ["♠", "♥", "♦", "♣"]
            for rank in ["6", "7", "8", "9", "10", "J", "Q", "K", "A"]]
    random.shuffle(deck)
    return deck


def card_value(card: str) -> int:
    rank = card[:-1]
    if rank in ("J", "Q", "K"):
        return 10
    if rank == "A":
        return 11
    return int(rank)


def score(hand: list[str]) -> int:
    total = sum(card_value(c) for c in hand)
    aces = sum(1 for c in hand if c[:-1] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


async def load_game(conn, room_id: str):
    row = await conn.fetchrow("SELECT state FROM game_room_games WHERE room_id=$1", room_id)
    if not row:
        return None
    state = row["state"]
    return json.loads(state) if isinstance(state, str) else state


async def save_game(conn, room_id: str, state: dict):
    await conn.execute("INSERT INTO game_room_games(room_id,state) VALUES($1,$2::jsonb) "
                       "ON CONFLICT(room_id) DO UPDATE SET state=EXCLUDED.state",
                       room_id, json.dumps(state))


def public_game(state: dict, player_id: str) -> dict:
    if player_id not in state["order"]:
        raise HTTPException(403, "Вы не участник этой комнаты")
    players = []
    for pid in state["order"]:
        p = state["players"][pid]
        own = pid == player_id
        players.append({"player_id": pid, "name": p["name"],
                        "cards": p["cards"] if own else [],
                        "card_count": len(p["cards"]),
                        "score": score(p["cards"]) if own else None,
                        "stood": p["stood"], "is_you": own})
    return {"status": state["status"], "players": players,
            "current_turn": state["current_turn"], "your_turn": state["current_turn"] == player_id,
            "winner": state.get("winner"), "message": state.get("message", ""),
            "rematch_ready": state.get("rematch_ready", []), "round": state.get("round", 1)}


async def broadcast():
    payload = {"rooms": await get_rooms()}
    dead = []
    for ws in list(subscribers):
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        subscribers.discard(ws)


@app.get("/health")
async def health():
    return {"ok": True, "service": "alaska-21-api", "database": "postgres" if pool else "memory"}


@app.get("/api/rooms")
async def list_rooms():
    return {"rooms": await get_rooms()}


@app.get("/api/profile")
async def player_profile(player_id: str):
    if not player_id or len(player_id) > 80:
        raise HTTPException(400, "Некорректный player_id")
    if pool:
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO player_balances(player_id,balance) VALUES($1,1000) ON CONFLICT DO NOTHING", player_id)
            balance = await conn.fetchval("SELECT balance FROM player_balances WHERE player_id=$1", player_id)
    else:
        balance = player_balances.setdefault(player_id, 1000)
    return {"player_id": player_id, "balance": balance, "currency": "DEMO"}



@app.post("/api/rooms")
async def create_room(body: RoomCreate):
    room_id = uuid4().hex[:8].upper()
    created_at = datetime.now(timezone.utc)
    room = {"id": room_id, "title": body.title, "mode": body.mode, "players": 1,
            "max_players": 2, "status": "Ожидание", "created_at": created_at.isoformat()}

    if pool:
        async with pool.acquire() as conn:
            async with conn.transaction():
                # Serialize room operations for this player. Old abandoned waiting
                # rooms are closed so they cannot permanently block room creation.
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", body.player_id)
                active_game = await conn.fetchval(
                    "SELECT COUNT(*) FROM game_room_members m JOIN game_rooms r ON r.id=m.room_id "
                    "WHERE m.player_id=$1 AND r.status='Игра'", body.player_id)
                if active_game:
                    raise HTTPException(409, "Вы уже участвуете в активной партии. Завершите её перед созданием новой комнаты.")
                await conn.execute(
                    "UPDATE game_rooms r SET status='Завершена' "
                    "WHERE r.status='Ожидание' AND EXISTS "
                    "(SELECT 1 FROM game_room_members m WHERE m.room_id=r.id AND m.player_id=$1)",
                    body.player_id)
                await conn.execute(
                    "INSERT INTO player_balances(player_id,balance) VALUES($1,1000) ON CONFLICT DO NOTHING",
                    body.player_id)
                await conn.execute(
                    "INSERT INTO game_rooms(id,title,mode,players,max_players,status,created_at) "
                    "VALUES($1,$2,$3,1,2,'Ожидание',$4)",
                    room_id, body.title, body.mode, created_at)
                await conn.execute(
                    "INSERT INTO game_room_members(room_id,player_id,player_name) VALUES($1,$2,$3)",
                    room_id, body.player_id, body.player_name)
    else:
        active_game = any(
            rooms[rid]["status"] == "Игра" and
            any(m["player_id"] == body.player_id for m in members.get(rid, []))
            for rid in rooms
        )
        if active_game:
            raise HTTPException(409, "Вы уже участвуете в активной партии. Завершите её перед созданием новой комнаты.")
        for rid, old_room in list(rooms.items()):
            if old_room["status"] == "Ожидание" and any(
                m["player_id"] == body.player_id for m in members.get(rid, [])
            ):
                old_room["status"] = "Завершена"
        player_balances.setdefault(body.player_id, 1000)
        rooms[room_id] = room
        members[room_id] = [{"player_id": body.player_id, "name": body.player_name}]

    await broadcast()
    return {"room": room, "player_id": body.player_id}


@app.post("/api/rooms/{room_id}/join")
async def join_room(room_id: str, body: JoinRoom):
    room_id = room_id.strip().upper()
    if pool:
        async with pool.acquire() as conn:
            async with conn.transaction():
                # Lock by player first, then by room, to avoid races/deadlocks
                # when the same player taps two different room invitations.
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", body.player_id)
                row = await conn.fetchrow("SELECT * FROM game_rooms WHERE id=$1 FOR UPDATE", room_id)
                if not row:
                    raise HTTPException(404, "Комната не найдена. Проверьте код и попробуйте ещё раз.")
                existing = await conn.fetchrow(
                    "SELECT player_id FROM game_room_members WHERE room_id=$1 AND player_id=$2",
                    room_id, body.player_id)
                if not existing and row["status"] != "Ожидание":
                    raise HTTPException(409, "Эта комната уже закрыта или игра началась.")
                if not existing and row["players"] >= row["max_players"]:
                    raise HTTPException(409, "Комната уже заполнена.")

                if not existing:
                    active_game = await conn.fetchval(
                        "SELECT COUNT(*) FROM game_room_members m JOIN game_rooms r ON r.id=m.room_id "
                        "WHERE m.player_id=$1 AND r.status='Игра' AND r.id<>$2",
                        body.player_id, room_id)
                    if active_game:
                        raise HTTPException(409, "Вы уже участвуете в другой партии. Сначала завершите её.")
                    # A stale waiting room from a previous attempt must not prevent
                    # this player from accepting a friend's invitation.
                    await conn.execute(
                        "UPDATE game_rooms r SET status='Завершена' "
                        "WHERE r.id<>$2 AND r.status='Ожидание' AND EXISTS "
                        "(SELECT 1 FROM game_room_members m WHERE m.room_id=r.id AND m.player_id=$1)",
                        body.player_id, room_id)
                    await conn.execute(
                        "INSERT INTO player_balances(player_id,balance) VALUES($1,1000) ON CONFLICT DO NOTHING",
                        body.player_id)
                    await conn.execute(
                        "INSERT INTO game_room_members(room_id,player_id,player_name) VALUES($1,$2,$3)",
                        room_id, body.player_id, body.player_name)
                    count = await conn.fetchval(
                        "SELECT COUNT(*) FROM game_room_members WHERE room_id=$1", room_id)
                    await conn.execute("UPDATE game_rooms SET players=$2 WHERE id=$1", room_id, count)
                    if count == 2:
                        rows = await conn.fetch(
                            "SELECT player_id,player_name FROM game_room_members WHERE room_id=$1 ORDER BY joined_at",
                            room_id)
                        order = [r["player_id"] for r in rows]
                        deck = new_deck()
                        state = {
                            "status": "playing", "order": order, "current_turn": order[0],
                            "deck": deck,
                            "players": {r["player_id"]: {
                                "name": r["player_name"], "cards": [deck.pop(), deck.pop()], "stood": False
                            } for r in rows},
                            "winner": None, "message": "Партия началась", "round": 1,
                            "rematch_ready": [], "settled": False
                        }
                        await save_game(conn, room_id, state)
                        await conn.execute("UPDATE game_rooms SET status='Игра' WHERE id=$1", room_id)

                state = await load_game(conn, room_id)
                current_room = await conn.fetchrow("SELECT * FROM game_rooms WHERE id=$1", room_id)
                result = {
                    "room": room_dict(current_room),
                    "game": public_game(state, body.player_id) if state else None
                }
    else:
        room = rooms.get(room_id)
        if not room:
            raise HTTPException(404, "Комната не найдена. Проверьте код и попробуйте ещё раз.")
        current = members.setdefault(room_id, [])
        existing = any(p["player_id"] == body.player_id for p in current)
        if not existing:
            if room["status"] != "Ожидание":
                raise HTTPException(409, "Эта комната уже закрыта или игра началась.")
            if len(current) >= room["max_players"]:
                raise HTTPException(409, "Комната уже заполнена.")
            active_game = any(
                rid != room_id and rooms[rid]["status"] == "Игра" and
                any(m["player_id"] == body.player_id for m in members.get(rid, []))
                for rid in rooms
            )
            if active_game:
                raise HTTPException(409, "Вы уже участвуете в другой партии. Сначала завершите её.")
            for rid, old_room in list(rooms.items()):
                if rid != room_id and old_room["status"] == "Ожидание" and any(
                    m["player_id"] == body.player_id for m in members.get(rid, [])
                ):
                    old_room["status"] = "Завершена"
            player_balances.setdefault(body.player_id, 1000)
            current.append({"player_id": body.player_id, "name": body.player_name})
            room["players"] = len(current)
            if len(current) == 2:
                order = [p["player_id"] for p in current]
                deck = new_deck()
                games[room_id] = {
                    "status": "playing", "order": order, "current_turn": order[0],
                    "deck": deck,
                    "players": {p["player_id"]: {
                        "name": p["name"], "cards": [deck.pop(), deck.pop()], "stood": False
                    } for p in current},
                    "winner": None, "message": "Партия началась", "round": 1,
                    "rematch_ready": [], "settled": False
                }
                room["status"] = "Игра"
        state = games.get(room_id)
        result = {"room": room, "game": public_game(state, body.player_id) if state else None}

    await broadcast()
    return result


@app.get("/api/rooms/{room_id}/game")
async def get_game(room_id: str, player_id: str):
    if pool:
        async with pool.acquire() as conn:
            state = await load_game(conn, room_id)
    else:
        state = games.get(room_id)
    if not state:
        return {"game": None, "waiting": True}
    return {"game": public_game(state, player_id)}


@app.post("/api/rooms/{room_id}/action")
async def game_action(room_id: str, body: GameAction):
    if body.action not in ("hit", "stand"):
        raise HTTPException(400, "Неизвестное действие")
    if pool:
        async with pool.acquire() as conn:
            async with conn.transaction():
                # Lock the saved game row so two rapid taps cannot overwrite each other.
                await conn.fetchrow("SELECT room_id FROM game_room_games WHERE room_id=$1 FOR UPDATE", room_id)
                state = await load_game(conn, room_id)
                if not state:
                    raise HTTPException(409, "Партия ещё не началась")
                if state["status"] != "playing":
                    raise HTTPException(409, "Партия завершена")
                if state["current_turn"] != body.player_id:
                    raise HTTPException(409, "Сейчас ход другого игрока")
                player = state["players"].get(body.player_id)
                if not player or player["stood"]:
                    raise HTTPException(403, "Нет активного хода")
                if body.action == "hit":
                    if not state["deck"]:
                        state["deck"] = new_deck()
                    player["cards"].append(state["deck"].pop())
                    if score(player["cards"]) > 21:
                        player["stood"] = True
                else:
                    player["stood"] = True
                active = [pid for pid in state["order"] if not state["players"][pid]["stood"]]
                if not active:
                    state["status"] = "finished"
                    scores = {pid: score(state["players"][pid]["cards"]) for pid in state["order"]}
                    valid = {pid: val for pid, val in scores.items() if val <= 21}
                    if not valid:
                        state["winner"] = None
                        state["message"] = "Перебор у обоих. Ничья."
                    else:
                        best = max(valid.values())
                        winners = [pid for pid, val in valid.items() if val == best]
                        state["winner"] = winners[0] if len(winners) == 1 else None
                        state["message"] = "Победитель: " + state["players"][winners[0]]["name"] if len(winners) == 1 else "Ничья."
                    await conn.execute("UPDATE game_rooms SET status='Завершена' WHERE id=$1", room_id)
                    if state.get("winner") and not state.get("settled"):
                        winner_id = state["winner"]
                        loser_id = next(pid for pid in state["order"] if pid != winner_id)
                        await conn.execute("INSERT INTO player_balances(player_id,balance) VALUES($1,1000),($2,1000) ON CONFLICT DO NOTHING", winner_id, loser_id)
                        await conn.execute("UPDATE player_balances SET balance=balance+100, updated_at=NOW() WHERE player_id=$1", winner_id)
                        await conn.execute("UPDATE player_balances SET balance=GREATEST(0,balance-100), updated_at=NOW() WHERE player_id=$1", loser_id)
                        await conn.execute("UPDATE alaska_admin_demo_stats SET demo_points=demo_points+10, wins=wins+1 WHERE id=1")
                        state["settled"] = True
                    await save_game(conn, room_id, state)
                else:
                    next_pid = next((pid for pid in state["order"] if pid in active and
                                     state["order"].index(pid) > state["order"].index(body.player_id)), active[0])
                    state["current_turn"] = next_pid
                    state["message"] = "Ход игрока " + state["players"][next_pid]["name"]
                await save_game(conn, room_id, state)
    else:
        state = games.get(room_id)
        if not state or state["status"] != "playing":
            raise HTTPException(409, "Партия ещё не началась или завершена")
        if state["current_turn"] != body.player_id:
            raise HTTPException(409, "Сейчас ход другого игрока")
        player = state["players"][body.player_id]
        if body.action == "hit":
            if not state["deck"]:
                state["deck"] = new_deck()
            player["cards"].append(state["deck"].pop())
            if score(player["cards"]) > 21:
                player["stood"] = True
        else:
            player["stood"] = True
        active = [pid for pid in state["order"] if not state["players"][pid]["stood"]]
        if not active:
            state["status"] = "finished"
            scores = {pid: score(state["players"][pid]["cards"]) for pid in state["order"]}
            valid = {pid: val for pid, val in scores.items() if val <= 21}
            best = max(valid.values()) if valid else None
            winners = [pid for pid, val in valid.items() if val == best] if valid else []
            state["winner"] = winners[0] if len(winners) == 1 else None
            state["message"] = ("Победитель: " + state["players"][winners[0]]["name"]) if len(winners) == 1 else "Ничья."
            rooms[room_id]["status"] = "Завершена"
            if state.get("winner") and not state.get("settled"):
                winner_id = state["winner"]
                loser_id = next(pid for pid in state["order"] if pid != winner_id)
                player_balances[winner_id] = player_balances.get(winner_id, 1000) + 100
                player_balances[loser_id] = max(0, player_balances.get(loser_id, 1000) - 100)
                admin_demo_totals["demo_points"] += 10
                admin_demo_totals["wins"] += 1
                state["settled"] = True
        else:
            state["current_turn"] = next((pid for pid in state["order"] if pid in active and
                state["order"].index(pid) > state["order"].index(body.player_id)), active[0])
            state["message"] = "Ход игрока " + state["players"][state["current_turn"]]["name"]
    await broadcast()
    return {"game": public_game(state, body.player_id)}


@app.post("/api/rooms/{room_id}/rematch")
async def request_rematch(room_id: str, body: RematchRequest):
    if pool:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.fetchrow("SELECT room_id FROM game_room_games WHERE room_id=$1 FOR UPDATE", room_id)
                state = await load_game(conn, room_id)
                if not state:
                    raise HTTPException(404, "Партия не найдена")
                if body.player_id not in state["order"]:
                    raise HTTPException(403, "Вы не участник этой комнаты")
                if state["status"] != "finished":
                    raise HTTPException(409, "Текущая партия ещё не завершена")
                ready = set(state.get("rematch_ready", []))
                ready.add(body.player_id)
                if len(ready) == 2:
                    deck = new_deck()
                    for pid in state["order"]:
                        state["players"][pid]["cards"] = [deck.pop(), deck.pop()]
                        state["players"][pid]["stood"] = False
                    state.update({"status": "playing", "deck": deck, "current_turn": state["order"][0],
                                  "winner": None, "message": "Новый раунд начался",
                                  "rematch_ready": [], "round": state.get("round", 1) + 1,
                                  "settled": False})
                    await conn.execute("UPDATE game_rooms SET status='Игра' WHERE id=$1", room_id)
                else:
                    state["rematch_ready"] = list(ready)
                    await conn.execute("UPDATE game_rooms SET status='Игра' WHERE id=$1", room_id)
                await save_game(conn, room_id, state)
                result = public_game(state, body.player_id)
    else:
        state = games.get(room_id)
        if not state:
            raise HTTPException(404, "Партия не найдена")
        if body.player_id not in state["order"]:
            raise HTTPException(403, "Вы не участник этой комнаты")
        if state["status"] != "finished":
            raise HTTPException(409, "Текущая партия ещё не завершена")
        ready = set(state.get("rematch_ready", []))
        ready.add(body.player_id)
        if len(ready) == 2:
            deck = new_deck()
            for pid in state["order"]:
                state["players"][pid]["cards"] = [deck.pop(), deck.pop()]
                state["players"][pid]["stood"] = False
            state.update({"status": "playing", "deck": deck, "current_turn": state["order"][0],
                          "winner": None, "message": "Новый раунд начался",
                          "rematch_ready": [], "round": state.get("round", 1) + 1,
                          "settled": False})
            rooms[room_id]["status"] = "Игра"
        else:
            state["rematch_ready"] = list(ready)
            rooms[room_id]["status"] = "Игра"
        result = public_game(state, body.player_id)
    await broadcast()
    return {"game": result}


@app.post("/api/rooms/{room_id}/leave")
async def leave_room(room_id: str, body: RematchRequest):
    if pool:
        async with pool.acquire() as conn:
            async with conn.transaction():
                member = await conn.fetchrow("SELECT player_id FROM game_room_members WHERE room_id=$1 AND player_id=$2", room_id, body.player_id)
                if not member:
                    raise HTTPException(404, "Вы не состоите в этой комнате")
                state = await load_game(conn, room_id)
                if state and state.get("status") == "playing":
                    state["status"] = "finished"
                    state["winner"] = None
                    state["message"] = "Игрок покинул стол. Раунд завершён без изменения баланса."
                    await save_game(conn, room_id, state)
                await conn.execute("UPDATE game_rooms SET status='Завершена' WHERE id=$1", room_id)
    else:
        if room_id not in rooms or not any(m["player_id"] == body.player_id for m in members.get(room_id, [])):
            raise HTTPException(404, "Вы не состоите в этой комнате")
        state = games.get(room_id)
        if state and state.get("status") == "playing":
            state["status"] = "finished"
            state["winner"] = None
            state["message"] = "Игрок покинул стол. Раунд завершён без изменения баланса."
        rooms[room_id]["status"] = "Завершена"
    await broadcast()
    return {"ok": True}



def require_admin(x_admin_password: str | None = Header(default=None)):
    if not ADMIN_PASSWORD:
        raise HTTPException(503, "Администратор не настроен: добавьте ADMIN_PASSWORD в Railway Variables")
    if not x_admin_password or not secrets.compare_digest(x_admin_password, ADMIN_PASSWORD):
        raise HTTPException(401, "Неверный пароль администратора")


@app.get("/api/admin/stats")
async def admin_demo_stats(_: None = Depends(require_admin)):
    if pool:
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT demo_points,wins FROM alaska_admin_demo_stats WHERE id=1")
            total = await conn.fetchval("SELECT COUNT(*) FROM player_balances")
        return {"demo_points": row["demo_points"] if row else 0, "wins": row["wins"] if row else 0,
                "players": total, "note": "Условная статистика; очки не переводятся игрокам и не имеют стоимости."}
    return {**admin_demo_totals, "players": len(player_balances),
            "note": "Условная статистика; очки не переводятся игрокам и не имеют стоимости."}


class AdminBalanceAdjust(BaseModel):
    player_id: str = Field(min_length=8, max_length=80)
    amount: int = Field(ge=-1000000, le=1000000)


@app.post("/api/admin/balance")
async def admin_adjust_balance(body: AdminBalanceAdjust, _: None = Depends(require_admin)):
    if pool:
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO player_balances(player_id,balance) VALUES($1,1000) ON CONFLICT DO NOTHING", body.player_id)
            await conn.execute("UPDATE player_balances SET balance=GREATEST(0,balance+$2), updated_at=NOW() WHERE player_id=$1",
                               body.player_id, body.amount)
            balance = await conn.fetchval("SELECT balance FROM player_balances WHERE player_id=$1", body.player_id)
    else:
        player_balances.setdefault(body.player_id, 1000)
        player_balances[body.player_id] = max(0, player_balances[body.player_id] + body.amount)
        balance = player_balances[body.player_id]
    return {"ok": True, "player_id": body.player_id, "balance": balance}


@app.get("/api/admin/rooms")
async def admin_list_rooms(_: None = Depends(require_admin)):
    if pool:
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT id,title,mode,players,max_players,status,created_at "
                                    "FROM game_rooms ORDER BY created_at DESC LIMIT 200")
        return {"rooms": [room_dict(row) for row in rows]}
    return {"rooms": sorted(rooms.values(), key=lambda r: r["created_at"], reverse=True)[:200]}


@app.delete("/api/admin/rooms/{room_id}")
async def admin_delete_room(room_id: str, _: None = Depends(require_admin)):
    if pool:
        async with pool.acquire() as conn:
            result = await conn.execute("DELETE FROM game_rooms WHERE id=$1", room_id)
        if result.endswith(" 0"):
            raise HTTPException(404, "Комната не найдена")
    else:
        if room_id not in rooms:
            raise HTTPException(404, "Комната не найдена")
        rooms.pop(room_id, None)
        members.pop(room_id, None)
        games.pop(room_id, None)
    await broadcast()
    return {"ok": True, "deleted": room_id}


@app.websocket("/ws/rooms")
async def rooms_socket(ws: WebSocket):
    await ws.accept()
    subscribers.add(ws)
    await ws.send_json({"rooms": await get_rooms()})
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        subscribers.discard(ws)
    except Exception:
        subscribers.discard(ws)
