"""사용자 알림 (Telegram Bot API) — 별도 큐, 실패 시 3회 재시도. 토큰이 없으면 꺼진다."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import httpx

log = logging.getLogger("rdl.notify")


class Notifier:
    def __init__(self, token: str, chat_id: str):
        self.enabled = bool(token and chat_id)
        self._url = f"https://api.telegram.org/bot{token}/sendMessage" if self.enabled else ""
        self._chat = chat_id
        self.q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        self.sent = 0
        self.failed = 0
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self.enabled:
            self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    def push(self, text: str) -> None:
        if not self.enabled:
            return
        try:
            self.q.put_nowait(f"[도어락] {text} · {datetime.now():%H:%M:%S}")
        except asyncio.QueueFull:
            self.failed += 1

    async def _worker(self) -> None:
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                text = await self.q.get()
                for attempt in range(3):
                    try:
                        r = await client.post(self._url, json={"chat_id": self._chat, "text": text})
                        if r.status_code == 200:
                            self.sent += 1
                            break
                        log.warning("알림 실패 HTTP %s", r.status_code)   # 토큰은 로그에 남기지 않는다
                    except httpx.HTTPError as e:
                        log.warning("알림 전송 오류: %s", type(e).__name__)
                    await asyncio.sleep(1.0 * (attempt + 1))
                else:
                    self.failed += 1
