from __future__ import annotations
from datetime import datetime, timezone
from uuid import uuid4
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import asyncio

app = FastAPI(title="ALASKA 21 API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

rooms: dict[str, dict] = {}
subscribers: set[WebSocket] = set()
class RoomCreate(BaseModel):
    title: str = Field(default="Новая комната", max_length=40)
    mode: str = Field(default="classic", max_length=20)
    max_players: int = Field(default=2, ge=2, le=2)

@app.get("/health")
async def health():
    return {"ok": True, "service": "alaska-21-api"}

@app.get("/api/rooms")
async def list_rooms():
    return {"rooms": [r for r in rooms.values() if r["status"] == "Ожидание"]}

async def broadcast():
    payload = {"rooms": list(rooms.values())}
    dead = []
    for ws in subscribers:
        try: await ws.send_json(payload)
        except Exception: dead.append(ws)
    for ws in dead: subscribers.discard(ws)

@app.post("/api/rooms")
async def create_room(body: RoomCreate):
    room_id = uuid4().hex[:8].upper()
    room = {"id": room_id, "title": body.title, "mode": body.mode, "players": 1, "max_players": body.max_players, "status": "Ожидание", "created_at": datetime.now(timezone.utc).isoformat()}
    rooms[room_id] = room
    await broadcast()
    return {"room": room}

@app.websocket("/ws/rooms")
async def rooms_socket(ws: WebSocket):
    await ws.accept()
    subscribers.add(ws)
    await ws.send_json({"rooms": list(rooms.values())})
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect:
        subscribers.discard(ws)
