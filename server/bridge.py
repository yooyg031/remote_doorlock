"""시리얼 브리지 — 라즈베리파이 ↔ 아두이노

- 수신은 전용 스레드가 pyserial로 읽고, 줄 단위로 asyncio 루프에 넘긴다 (지연 최소화: 받는 즉시 전달).
- 명령은 한 번에 하나(Stop-and-Wait). 2 s 안에 RES가 없으면 같은 번호로 1회 재전송.
- 포트를 열면 UNO가 리셋되므로 포트는 한 번 열어 유지하고, BOOT 이벤트(최대 3 s)를 기다린 뒤 명령한다.
- 5 s마다 PING, 3회 연속 무응답이면 링크 다운으로 보고 포트를 다시 연다.
"""
from __future__ import annotations

import asyncio
import secrets
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import serial

from . import proto

log = logging.getLogger("rdl.bridge")


class CommandError(Exception):
    pass


@dataclass
class Counters:
    rx_frames: int = 0
    tx_frames: int = 0
    cs_errors: int = 0       # 우리 쪽 수신 체크섬 오류 + UNO가 보고한 ERR_CS
    fmt_errors: int = 0
    retries: int = 0
    timeouts: int = 0
    reconnects: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Pending:
    seq: int
    op: str
    body: str
    fut: asyncio.Future
    sent_at: float = 0.0
    tries: int = 0


@dataclass
class LinkState:
    up: bool = False
    port_open: bool = False
    last_rx: float = 0.0
    serial_rtt_ms: float | None = None
    misses: int = 0


Callback = Callable[[dict], None]


class SerialBridge:
    def __init__(self, port: str, baud: int, on_message: Callback, *,
                 cmd_timeout: float = 2.0, ping_interval: float = 5.0, boot_wait: float = 3.0):
        self.port, self.baud = port, baud
        self.on_message = on_message
        self.cmd_timeout = cmd_timeout
        self.ping_interval = ping_interval
        self.boot_wait = boot_wait
        self.counters = Counters()
        self.link = LinkState()
        self._ser: serial.Serial | None = None
        self._wlock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._seq = 0
        self._port_epoch = 0
        self._pending: Pending | None = None
        self._cmd_lock: asyncio.Lock | None = None
        self._ready: asyncio.Event | None = None
        self._tasks: list[asyncio.Task] = []
        self._reopen_req = False

    # ── 수명 주기 ───────────────────────────────────────
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._cmd_lock = asyncio.Lock()
        self._ready = asyncio.Event()
        self._running = True
        self._thread = threading.Thread(target=self._reader, name="rdl-serial", daemon=True)
        self._thread.start()
        self._tasks.append(asyncio.create_task(self._watch()))

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        with self._wlock:
            if self._ser:
                try:
                    self._ser.close()
                except Exception:
                    pass
        if self._thread:
            self._thread.join(timeout=1)

    @property
    def busy(self) -> bool:
        return self._cmd_lock is not None and self._cmd_lock.locked()

    # ── 수신 스레드 ─────────────────────────────────────
    def _reader(self) -> None:
        buf = bytearray()
        while self._running:
            if self._reopen_req and self._ser is not None:
                self._reopen_req = False
                self._drop_port()
                continue
            if self._ser is None:
                try:
                    ser = serial.Serial(self.port, self.baud, timeout=0.02, write_timeout=self.cmd_timeout)
                    buf.clear()
                    with self._wlock:
                        self._ser = ser
                        self._port_epoch += 1
                        epoch = self._port_epoch
                    self.link.port_open = True
                    self._post(self._on_open, epoch)
                    log.info("시리얼 열림 %s %d bps", self.port, self.baud)
                except (serial.SerialException, OSError) as e:
                    self.link.port_open = False
                    log.debug("시리얼 열기 실패: %s", e)
                    time.sleep(1.0)
                    continue
            try:
                chunk = self._ser.read(256)
            except (serial.SerialException, OSError, TypeError, AttributeError) as e:
                log.warning("시리얼 오류, 재연결: %s", e)
                self._drop_port()
                continue
            if not chunk:
                continue
            buf.extend(chunk)
            while True:
                i = buf.find(b"\n")
                if i < 0:
                    if len(buf) > proto.FRAME_MAX * 4:
                        buf.clear()
                    break
                line = bytes(buf[: i + 1])
                del buf[: i + 1]
                self._post(self._on_line, line, time.monotonic())

    def _drop_port(self) -> None:
        with self._wlock:
            try:
                if self._ser:
                    self._ser.close()
            except Exception:
                pass
            self._ser = None
            self._port_epoch += 1
        self.link.port_open = False
        self.counters.reconnects += 1
        self._post(self._on_drop)
        time.sleep(0.5)

    def _post(self, fn, *args) -> None:
        if self._loop and self._running:
            self._loop.call_soon_threadsafe(fn, *args)

    # ── 루프 쪽 처리 ────────────────────────────────────
    def _on_open(self, epoch: int) -> None:
        self._ready.clear()
        # 포트를 연 순간 UNO가 리셋된다 → BOOT를 기다리고, 오지 않으면 boot_wait 뒤 진행
        def finish_wait():
            if self._port_epoch == epoch:
                self._ready.set()

        self._loop.call_later(self.boot_wait, finish_wait)

    def _on_drop(self) -> None:
        self._ready.clear()
        self._fail_pending("시리얼 연결 끊김 · 실행 결과 미확인")
        self._set_link(False)

    def _set_link(self, up: bool) -> None:
        if self.link.up != up:
            self.link.up = up
            self.on_message({"t": "link", "uno": "up" if up else "down", "ts": time.time()})

    def _on_line(self, line: bytes, t: float) -> None:
        raw = line.decode("utf-8", errors="replace").strip()
        try:
            f = proto.decode(line)
        except proto.FrameError as e:
            if e.code == "CHECKSUM":
                self.counters.cs_errors += 1
            else:
                self.counters.fmt_errors += 1
            safe_raw = "[KEYPRESS]" if b",KEYPRESS," in line else raw
            self.on_message({"t": "raw", "dir": "rx", "raw": safe_raw, "err": e.code, "ts": time.time()})
            return
        self.counters.rx_frames += 1
        self.link.last_rx = t
        self.link.misses = 0
        self._set_link(True)
        kind = f[0]
        if kind == "TLM":
            self.on_message({"t": "tlm", **proto.parse_tlm(f), "raw": raw, "ts": time.time()})
        elif kind == "EVT":
            msg = ",".join(f[3:]) if len(f) > 3 else ""
            if f[2] == "SYS" and msg == "BOOT":
                with self._wlock:
                    self._port_epoch += 1
                self._ready.set()
                self._fail_pending("UNO 재시작 · 실행 결과 미확인")
            self.on_message({"t": "evt", "src": f[2], "msg": msg, "raw": raw, "ts": time.time()})
        elif kind == "RES":
            seq = int(f[1]) if f[1].isdigit() else -1
            ok = len(f) > 3 and f[3] == "OK"
            msg = ",".join(f[4:]) if len(f) > 4 else ""
            if not ok and msg == "ERR_CS":
                self.counters.cs_errors += 1
            p = self._pending
            if p and seq == p.seq and len(f) >= 4 and f[2] == p.op and not p.fut.done():
                rtt = (t - p.sent_at) * 1000
                if p.op == "PING":
                    self.link.serial_rtt_ms = round(rtt, 1)
                p.fut.set_result({"ok": ok, "msg": msg, "raw": raw, "rtt_ms": round(rtt, 1)})
            else:
                self.on_message({"t": "raw", "dir": "rx", "raw": raw, "ts": time.time()})

    def _fail_pending(self, why: str) -> None:
        p = self._pending
        if p and not p.fut.done():
            p.fut.set_exception(CommandError(why))

    def _write(self, body: str, epoch: int, retry: bool) -> str:
        frame = proto.encode(body)
        with self._wlock:
            if not self._ser or epoch != self._port_epoch:
                if retry:
                    raise CommandError("시리얼 연결 변경 · 실행 결과 미확인")
                raise CommandError("시리얼 연결 변경 · 기존 요청 취소")
            try:
                self._ser.write(frame)
            except (serial.SerialException, OSError) as exc:
                raise CommandError("시리얼 전송 오류 · 실행 결과 미확인") from exc
        self.counters.tx_frames += 1
        raw = frame.decode("utf-8").strip()
        self.on_message({"t": "raw", "dir": "tx", "raw": raw, "ts": time.time()})
        return raw

    # ── 명령 ────────────────────────────────────────────
    async def command(self, op: str, *args) -> dict:
        """명령 1건 송신 → RES 대기. 반환 {'ok','msg','raw','rtt_ms','seq'}"""
        epoch = self._port_epoch
        if not self.link.port_open:
            raise CommandError("시리얼 미연결")
        async with self._cmd_lock:
            if epoch != self._port_epoch:
                raise CommandError("시리얼 연결 변경 · 기존 요청 취소")
            try:
                await asyncio.wait_for(self._ready.wait(), self.boot_wait + 0.5)
            except asyncio.TimeoutError:
                pass
            if op in {"UNLOCK", "LOCK", "SERVO", "SIM"}:
                token = secrets.token_hex(4)
                try:
                    lease = await self._exchange(epoch, "LEASE", token, attempts=1, timeout=min(1.0, self.cmd_timeout))
                except CommandError as exc:
                    raise CommandError("현장장치 준비 응답 없음 · 구동 명령 미전송") from exc
                if not lease["ok"] or lease["msg"] != "READY":
                    raise CommandError("현장장치가 구동 허가를 지원하지 않음 · 구동 명령 미전송")
                args = (*args, token)
            return await self._exchange(epoch, op, *args)

    async def _exchange(self, epoch: int, op: str, *args, attempts: int = 2, timeout: float | None = None) -> dict:
        self._seq = (self._seq + 1) % 1000
        body = ",".join(["CMD", f"{self._seq:03d}", op, *map(str, args)])
        p = Pending(self._seq, op, body, self._loop.create_future())
        self._pending = p
        try:
            for attempt in range(attempts):
                if p.fut.done():
                    return {**p.fut.result(), "seq": p.seq}
                p.tries = attempt + 1
                p.sent_at = time.monotonic()
                self._write(body, epoch, retry=attempt != 0)
                try:
                    result = await asyncio.wait_for(asyncio.shield(p.fut), timeout or self.cmd_timeout)
                    return {**result, "seq": p.seq}
                except asyncio.TimeoutError:
                    if attempt + 1 < attempts:
                        self.counters.retries += 1
                        log.info("응답 없음, 재전송 seq=%03d %s", p.seq, op)
            self.counters.timeouts += 1
            raise CommandError("현장장치 응답 없음 · 실행 결과 미확인")
        finally:
            self._pending = None

    async def _watch(self) -> None:
        """연결 감시: 유휴 시 PING, 3회 연속 실패면 링크 다운 + 포트 재오픈"""
        while True:
            await asyncio.sleep(self.ping_interval)
            if not self.link.port_open or self.busy:
                continue
            try:
                await self.command("PING")
            except CommandError:
                self.link.misses += 1
                if self.link.misses >= 3:
                    self._set_link(False)
                    self.link.misses = 0
                    self._reopen_req = True   # 수신 스레드가 포트를 닫고 다시 연다
            self.on_message({"t": "stats", "counters": self.counters.as_dict(),
                             "serial_rtt_ms": self.link.serial_rtt_ms, "ts": time.time()})
