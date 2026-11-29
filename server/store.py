"""이벤트 기록 (SQLite) — 전용 스레드가 쓰기를 맡아 제어·트윈 전달 경로를 막지 않는다."""
from __future__ import annotations

import logging
import queue
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

log = logging.getLogger("rdl.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id    INTEGER PRIMARY KEY AUTOINCREMENT,
  ts    TEXT NOT NULL,
  src   TEXT NOT NULL,      -- REMOTE / KEYPAD / AUTO / ULTRA / DOOR / SYS / LINK / AUTH
  kind  TEXT NOT NULL,      -- cmd / res / evt / link / auth
  msg   TEXT NOT NULL,
  ok    INTEGER,
  user  TEXT,
  ip    TEXT,
  raw   TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.q: queue.Queue = queue.Queue(maxsize=10000)
        self.failed = 0
        self._t = threading.Thread(target=self._worker, name="rdl-store", daemon=True)
        con = sqlite3.connect(path)
        con.executescript(SCHEMA)
        con.execute("PRAGMA journal_mode=WAL")
        con.close()

    def start(self) -> None:
        self._t.start()

    def stop(self) -> None:
        self.q.put(None)

    def add(self, src: str, kind: str, msg: str, ok: bool | None = None,
            user: str | None = None, ip: str | None = None, raw: str | None = None) -> None:
        row = (datetime.now().isoformat(timespec="milliseconds"), src, kind, msg,
               None if ok is None else int(ok), user, ip, raw)
        try:
            self.q.put_nowait(row)
        except queue.Full:
            self.failed += 1

    def _worker(self) -> None:
        con = sqlite3.connect(self.path)
        while True:
            row = self.q.get()
            if row is None:
                break
            try:
                with con:  # 1건 = 1트랜잭션
                    con.execute("INSERT INTO events(ts,src,kind,msg,ok,user,ip,raw) VALUES (?,?,?,?,?,?,?,?)", row)
            except sqlite3.Error as e:
                self.failed += 1
                log.error("기록 실패: %s", e)
        con.close()

    def recent(self, limit: int = 50, src: str | None = None) -> list[dict]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        try:
            if src:
                rows = con.execute("SELECT * FROM events WHERE src=? ORDER BY id DESC LIMIT ?", (src, limit)).fetchall()
            else:
                rows = con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def ok(self) -> bool:
        try:
            con = sqlite3.connect(self.path)
            con.execute("SELECT 1")
            con.close()
            return True
        except sqlite3.Error:
            return False
