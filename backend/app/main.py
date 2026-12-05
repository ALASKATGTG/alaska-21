from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

import asyncpg
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

DATABASE_URL = os.getenv("DATABASE_URL")
pool: asyncpg.Pool | None = None
rooms: dict[str, dict] = {}
subscribers: set[WebSocket] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    if DATABASE_URL:
        pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
        async with pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS game_rooms (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    players INTEGER NOT NULL DEFAULT 1,
                    max_players INTEGER NOT NULL DEFAULT 2,
                    status TEXT NOT NULL DEFAULT 'Ожидание',
                    created_at TIMESTAMPTZ NOT NULL
                )
            """)
    yield
    if pool:
        await pool.close()
        pool = None


app = FastAPI(title="ALASKA 21 API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class RoomCreate(BaseModel):
    title: str = Field(default="Новая комната", max_length=40)
    mode: str = Field(default="classic", max_length=20)
    max_players: int = Field(default=2, ge=2, le=2)


def room_dict(row) -> dict:
    created_at = row["created_at"]
    return {
        "id": row["id"],
        "title": row["title"],
        "mode": row["mode"],
        "players": row["players"],
        "max_players": row["max_players"],
        "status": row["status"],
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
    }


async def get_rooms() -> list[dict]:
    if pool:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, title, mode, players, max_players, status, created_at "
                "FROM game_rooms WHERE status = 'Ожидание' ORDER BY created_at DESC"
            )
        return [room_dict(row) for row in rows]
    return [r for r in rooms.values() if r["status"] == "Ожидание"]


@app.get("/health")
async def health():
    return {"ok": True, "service": "alaska-21-api", "database": "postgres" if pool else "memory"}


@app.get("/api/rooms")
async def list_rooms():
    return {"rooms": await get_rooms()}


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


@app.post("/api/rooms")
async def create_room(body: RoomCreate):
    room_id = uuid4().hex[:8].upper()
    created_at = datetime.now(timezone.utc)
    room = {
        "id": room_id,
        "title": body.title,
        "mode": body.mode,
        "players": 1,
        "max_players": body.max_players,
        "status": "Ожидание",
        "created_at": created_at.isoformat(),
    }
    if pool:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO game_rooms (id, title, mode, players, max_players, status, created_at) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7)",
                room_id, body.title, body.mode, 1, body.max_players, "Ожидание", created_at,
            )
    else:
        rooms[room_id] = room
    await broadcast()
    return {"room": room}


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
