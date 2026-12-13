"""Telegram 알림을 별도 큐에서 최대 3회 전송합니다."""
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
        # HTTPX INFO includes the full Bot API URL, including the token.
        http_log = logging.getLogger("httpx")
        if http_log.isEnabledFor(logging.INFO):
            http_log.setLevel(logging.WARNING)
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                text = await self.q.get()
                for attempt in range(3):
                    try:
                        r = await client.post(self._url, json={"chat_id": self._chat, "text": text})
                        if r.status_code == 200 and r.json().get("ok") is True:
                            self.sent += 1
                            break
                        log.warning("알림 실패 HTTP %s", r.status_code)   # 토큰은 로그에 남기지 않는다
                        if r.status_code == 429:
                            delay = int(r.json().get("parameters", {}).get("retry_after", 3))
                            await asyncio.sleep(max(1, delay))
                            continue
                        if 400 <= r.status_code < 500 and r.status_code != 408:
                            self.failed += 1
                            break
                    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
                        log.warning("알림 전송 오류: %s", type(e).__name__)
                    await asyncio.sleep(1.0 * (attempt + 1))
                else:
                    self.failed += 1
