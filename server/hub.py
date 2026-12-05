"""WebSocket 허브 — 연결별 송신 큐로 느린 클라이언트가 다른 클라이언트를 막지 않게 한다."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("rdl.hub")


class Client:
    def __init__(self, ws: WebSocket, user: str, ip: str):
        self.ws, self.user, self.ip = ws, user, ip
        self.armed = False                 # 개발자 제어 인터록 (연결마다 따로)
        self.recent: dict[str, tuple[float, tuple, dict | None]] = {}
        self.q: asyncio.Queue[str] = asyncio.Queue(maxsize=400)
        self.dropped = 0
        self.task: asyncio.Task | None = None

    async def pump(self) -> None:
        try:
            while True:
                await self.ws.send_text(await self.q.get())
        except Exception:
            pass


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()

    async def add(self, c: Client) -> None:
        c.task = asyncio.create_task(c.pump())
        self.clients.add(c)

    def remove(self, c: Client) -> None:
        self.clients.discard(c)
        if c.task:
            c.task.cancel()

    def send(self, c: Client, obj: dict) -> None:
        self._put(c, json.dumps(obj, ensure_ascii=False))

    def broadcast(self, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False)
        for c in list(self.clients):
            self._put(c, data)

    @staticmethod
    def _put(c: Client, data: str) -> None:
        try:
            c.q.put_nowait(data)
        except asyncio.QueueFull:
            # 밀린 클라이언트: 오래된 것을 버리고 최신 상태를 우선한다
            try:
                c.q.get_nowait()
                c.q.put_nowait(data)
            except Exception:
                pass
            c.dropped += 1
