"""RDL 라즈베리파이 서버 (FastAPI)

- /ws        : 디지털 트윈 WebSocket — 텔레메트리·이벤트 푸시와 제어 명령을 연결 하나로 처리
- /stream.mjpg: 카메라 MJPEG (별도 스트림)
- /api/*     : 헬스체크, 기록 조회
수신 프레임은 곧바로 브로드캐스트하고, 기록(SQLite)과 알림(Telegram)은 각자 큐로 넘겨 전달 경로를 막지 않는다.
"""
from __future__ import annotations

import asyncio
import csv
import io
import ipaddress
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import (FileResponse, JSONResponse, PlainTextResponse, RedirectResponse,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .auth import LoginLimiter, verify_password
from .bridge import CommandError, SerialBridge
from .camera import Camera
from .rfid_test import RfidTest
from .config import Settings, is_loopback
from .hub import Client, Hub
from .notifier import Notifier
from .store import Store

log = logging.getLogger("rdl.app")
STATIC = Path(__file__).parent / "static"

NORMAL_OPS = {"UNLOCK", "LOCK", "PING", "STATUS"}
DEV_OPS = {"SERVO", "LED", "BUZZ"}             # 로그인 + 개발자 인터록이 모두 필요
MOTION_OPS = {"UNLOCK", "LOCK", "SERVO"}

# 알림 대상 이벤트 (출처, 메시지) → 알림 문구
NOTIFY = {
    ("DOOR", "문짝 열림"): "문 열림 · 리드 스위치 감지",
    ("DOOR", "문짝 닫힘"): "문 닫힘 · 리드 스위치 감지",
    ("DOOR", "잠금 위치에서 문 열림"): "도어락 경고 — 잠금 위치에서 문 열림 감지",
    ("KEYPAD", "문 열림"): "잠금 해제 · 현장 키패드",
    ("KEYPAD", "문 닫힘"): "잠금 · 현장 키패드",
    ("AUTO", "문 닫힘"): "자동 재잠금",
    ("KEYPAD", "인증 실패"): "키패드 인증 실패",
    ("KEYPAD", "입력 차단"): "키패드 5회 실패 — 30초 입력 차단",
    ("DOOR", "장시간 열림"): "문짝이 60초 이상 열려 있습니다",
    ("DOOR", "문짝 열림(잠금 중)"): "잠긴 상태에서 문짝 열림 감지 — 확인 필요",
    ("DOOR", "잠금 중단"): "잠그는 중 문짝이 열려 잠금을 중단했습니다",
    ("ULTRA", "방문객 접근"): "방문객 접근 · 50cm 이내",
    ("SYS", "BOOT"): "현장장치 재시작",
}


def client_ip(conn) -> str:
    host = conn.client.host if conn.client else ""
    # tailscale serve는 로컬 프록시 → 원래 주소는 X-Forwarded-For (로컬에서 온 경우에만 신뢰)
    if host in ("127.0.0.1", "::1"):
        xff = conn.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
    return host


def via_of(ip: str) -> str:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "알 수 없음"
    if a in ipaddress.ip_network("100.64.0.0/10"):
        return "Tailscale"
    if a.is_loopback:
        return "로컬"
    return "LAN" if a.is_private else "외부"


class NoLoginProxyGuard:
    def __init__(self, app, *, identity_required: bool):
        self.app = app
        self.identity_required = identity_required

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        peer = scope.get("client")
        allowed = bool(peer and is_loopback(peer[0]))
        health_probe = scope["type"] == "http" and scope["path"] == "/healthz"
        if allowed and self.identity_required and not health_probe:
            identity = Headers(scope=scope).getlist("tailscale-user-login")
            allowed = len(identity) == 1 and bool(identity[0].strip())
        if allowed:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
        else:
            await JSONResponse({"error": "허용된 로컬 프록시 경유 필요"}, status_code=403)(scope, receive, send)


def create_app(settings: Settings) -> FastAPI:
    if not settings.login_required and settings.host != "localhost" and not is_loopback(settings.host):
        raise ValueError("무로그인 모드에서는 RDL_HOST를 루프백 주소로 설정하세요.")
    hub = Hub()
    store = Store(settings.db_path)
    notifier = Notifier(settings.telegram_token, settings.telegram_chat_id)
    camera = Camera(settings.camera, vision={
        "mode": settings.vision_mode, "face": settings.vision_face, "model_path": settings.vision_model,
        "hog_frames": settings.vision_hog_frames, "hold_s": settings.vision_hold_s})
    limiter = LoginLimiter()
    started = time.time()
    state: dict = {"tlm": None}
    simulation = {"active": False, "status": None, "muted": False}
    loop: asyncio.AbstractEventLoop | None = None
    rfid_task: asyncio.Task | None = None
    last_rfid_result: dict | None = None

    def record_rfid(code: str, kind: str, text: str, ok: bool) -> None:
        nonlocal last_rfid_result
        last_rfid_result = {"code": code, "ts": time.time()}
        store.add("RFID", kind, text, ok)

    async def handle_rfid_tap():
        if simulation["active"]:
            try:
                await bridge.command("SIM", "RFID")
            except CommandError:
                log.debug("Simulation RFID command could not reach Uno")
            return
        if not bridge.link.up:
            record_rfid("offline", "res", "개방 요청 미전송 · Uno 미연결", False)
            return
        if bridge.busy:
            record_rfid("busy", "res", "개방 요청 미전송 · 다른 명령 처리 중", False)
            return
        try:
            result = await bridge.command("UNLOCK")
        except CommandError:
            record_rfid("unknown", "res", "개방 지령 결과 미확인", False)
            return
        if result["ok"]:
            record_rfid("commanded", "res", "개방 지령 완료", True)
            notifier.push("잠금 해제 · RFID 태그")
        else:
            record_rfid("rejected", "res", "개방 지령 거부", False)

    def queue_rfid_tap():
        nonlocal rfid_task
        if rfid_task is None or rfid_task.done():
            rfid_task = asyncio.create_task(handle_rfid_tap())

    def on_tag_present(_: str | None):
        if loop is not None:
            loop.call_soon_threadsafe(queue_rfid_tap)

    rfid = RfidTest(on_tag_present)

    def on_message(m: dict) -> None:
        t = m.get("t")
        if t == "tlm":
            state["tlm"] = m
        elif t == "evt":
            if m["src"] == "KEYPRESS":
                if m["msg"] in {"DIGIT", "STAR", "HASH", "A", "B", "C", "D"}:
                    hub.broadcast({"t": "key", "key": m["msg"]})
                elif len(m["msg"]) == 1 and m["msg"] in "0123456789":
                    hub.broadcast({"t": "key", "key": m["msg"] if settings.login_required else "DIGIT"})
                return
            if m["src"] == "SIM":
                status = m["msg"]
                if status in {"MUTE_ON", "MUTE_OFF"}:
                    simulation["muted"] = status == "MUTE_ON"
                else:
                    if status in {"START", "STOP"}:
                        simulation["active"] = status == "START"
                    simulation["status"] = status
            if m["src"] == "SYS" and m["msg"] == "BOOT":
                state["tlm"] = None
                simulation.update(active=False, status=None, muted=False)
            store.add(m["src"], "evt", m["msg"], raw=m.get("raw"))
            text = NOTIFY.get((m["src"], m["msg"]))
            if text is None and m["src"] == "ULTRA" and "실패" in m["msg"]:
                text = "방문객 " + m["msg"]
            if text:
                notifier.push(text)
        elif t == "link":
            if m["uno"] == "down":
                state["tlm"] = None
                simulation.update(active=False, status=None, muted=False)
            store.add("LINK", "link", m["uno"])
            notifier.push("현장장치 연결 " + ("복구" if m["uno"] == "up" else "끊김"))
        hub.broadcast(m)

    bridge = SerialBridge(settings.serial_port, settings.baud, on_message,
                          cmd_timeout=settings.cmd_timeout_s, ping_interval=settings.ping_interval_s,
                          boot_wait=settings.boot_wait_s)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal loop
        loop = asyncio.get_running_loop()
        store.start()
        notifier.start()
        await asyncio.to_thread(camera.start)
        await bridge.start()
        log.info("RDL 서버 시작 v%s (시리얼 %s, %d bps)", __version__, settings.serial_port, settings.baud)
        rfid.start()
        try:
            yield
        finally:
            await asyncio.to_thread(rfid.stop)
            if rfid_task is not None:
                rfid_task.cancel()
                await asyncio.gather(rfid_task, return_exceptions=True)
            loop = None
            await bridge.stop()
            await notifier.stop()
            camera.stop()
            store.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="rdl_session",
                       same_site="strict", https_only=settings.cookie_secure, max_age=12 * 3600)
    if not settings.login_required:
        app.add_middleware(NoLoginProxyGuard, identity_required=settings.tailscale_identity_required)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.state.bridge, app.state.store, app.state.hub = bridge, store, hub

    # DCR-002: 로그인을 끄면(기본) 모든 접속을 'web' 사용자로 본다.
    # 노출 범위는 127.0.0.1 바인딩 + tailscale serve(tailnet 기기만)로 제한하고, 개발자 명령 인터록은 그대로 둔다.
    anon = None if settings.login_required else "web"

    def user_of(req) -> str | None:
        return req.session.get("user") or anon

    # ── 페이지 · 로그인 ────────────────────────────────
    @app.get("/")
    async def index(request: Request):
        if not user_of(request):
            return RedirectResponse("/login", status_code=303)
        return FileResponse(STATIC / "twin.html", headers={"Cache-Control": "no-store"})

    @app.get("/login")
    async def login_page():
        if not settings.login_required:
            return RedirectResponse("/", status_code=303)
        return FileResponse(STATIC / "login.html", headers={"Cache-Control": "no-store"})

    @app.post("/login")
    async def login(request: Request, username: str = Form(...), password: str = Form(...)):
        if not settings.login_required:
            return RedirectResponse("/", status_code=303)
        ip = client_ip(request)
        if limiter.blocked(ip):
            store.add("AUTH", "auth", "로그인 차단(시도 초과)", False, username[:32], ip)
            return RedirectResponse("/login?e=locked", status_code=303)
        ok = username == settings.admin_user and verify_password(password, settings.admin_pass_hash)
        if not ok:
            limiter.fail(ip)
            store.add("AUTH", "auth", "로그인 실패", False, username[:32], ip)
            return RedirectResponse("/login?e=1", status_code=303)
        limiter.reset(ip)
        request.session.clear()
        request.session["user"] = username
        store.add("AUTH", "auth", "로그인", True, username, ip)
        return RedirectResponse("/", status_code=303)

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login" if settings.login_required else "/", status_code=303)

    # ── 영상 ───────────────────────────────────────────
    @app.get("/stream.mjpg")
    async def stream(request: Request):
        if not user_of(request):
            return JSONResponse({"error": "로그인 필요"}, status_code=401)
        if not camera.available:
            return JSONResponse({"error": "카메라 사용 불가", "detail": camera.error}, status_code=503)
        return StreamingResponse(camera.frames(), media_type="multipart/x-mixed-replace; boundary=FRAME",
                                 headers={"Cache-Control": "no-store"})

    # ── API ────────────────────────────────────────────
    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "uno_link": bridge.link.up}

    @app.get("/api/health")
    async def health(request: Request):
        if not user_of(request):
            return JSONResponse({"error": "로그인 필요"}, status_code=401)
        return {
            "version": __version__,
            "uptime_s": round(time.time() - started),
            "serial": {"port": settings.serial_port, "baud": settings.baud, "port_open": bridge.link.port_open,
                       "link_up": bridge.link.up, "serial_rtt_ms": bridge.link.serial_rtt_ms},
            "counters": bridge.counters.as_dict(),
            "camera": {"available": camera.available, "error": camera.error, "detector": camera.detector,
                       "vision": camera.vision},
            "rfid": {"enabled": True, "reader": rfid.snapshot,
                     "last_result": last_rfid_result},
            "db": {"ok": store.ok(), "write_failed": store.failed},
            "notifier": {"enabled": notifier.enabled, "sent": notifier.sent, "failed": notifier.failed},
            "clients": len(hub.clients),
        }

    @app.get("/api/hardware-test")
    async def hardware_test(request: Request):
        if not user_of(request):
            return JSONResponse({"error": "로그인 필요"}, status_code=401)
        if not settings.hardware_test:
            return JSONResponse({"error": "시험 모드 꺼짐"}, status_code=404)
        return JSONResponse(rfid.snapshot, headers={"Cache-Control": "no-store"})

    @app.get("/api/logs")
    async def logs(request: Request, limit: int = 50, src: str | None = None):
        if not user_of(request):
            return JSONResponse({"error": "로그인 필요"}, status_code=401)
        return await asyncio.to_thread(store.recent, max(1, min(limit, 500)), src)

    @app.get("/api/logs.csv")
    async def logs_csv(request: Request, limit: int = 500):
        if not user_of(request):
            return JSONResponse({"error": "로그인 필요"}, status_code=401)
        rows = await asyncio.to_thread(store.recent, max(1, min(limit, 5000)), None)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "ts", "src", "kind", "msg", "ok", "user", "ip", "raw"])
        for r in rows:
            w.writerow([r[k] for k in ("id", "ts", "src", "kind", "msg", "ok", "user", "ip", "raw")])
        return PlainTextResponse("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": "attachment; filename=rdl_events.csv"})

    # ── WebSocket ──────────────────────────────────────
    async def handle_cmd(c: Client, msg: dict) -> None:
        op = str(msg.get("op", "")).upper()
        cid = str(msg.get("id", ""))[:32]

        def reply(ok: bool, text: str, **kw) -> None:
            hub.send(c, {"t": "res", "id": cid, "op": op, "ok": ok, "msg": text, "ts": time.time(), **kw})

        test_ops = {"SIM", "MUTE"}
        if op in test_ops and not settings.hardware_test:
            return reply(False, "시험 모드 꺼짐")
        if op not in NORMAL_OPS | DEV_OPS | test_ops:
            return reply(False, "허용되지 않은 명령")
        if op in DEV_OPS and not c.armed:
            return reply(False, "개발자 제어 인터록이 꺼져 있음")
        args: list = []
        try:
            if op in test_ops:
                action = str(msg.get("arg", "")).upper()
                allowed = {"ON", "OFF"} if op == "MUTE" else {"START", "STOP"}
                if action not in allowed:
                    raise ValueError
                if op == "SIM" and action == "START" and msg.get("confirmed") is not True:
                    return reply(False, "벤치 시험 시작을 확인해 주세요")
                args = [action]
            elif op == "SERVO":
                deg = msg.get("arg")
                if type(deg) is not int or not 0 <= deg <= 90:
                    raise ValueError
                args = [deg]
            elif op == "LED":
                which = str(msg.get("arg", "G")).upper()
                if which not in ("G", "R"):
                    raise ValueError
                args = [which, max(100, min(int(msg.get("ms", 1500)), 5000))]
            elif op == "BUZZ":
                args = [max(50, min(int(msg.get("ms", 300)), 2000))]
        except (TypeError, ValueError):
            return reply(False, "인자 오류")
        now = time.monotonic()
        signature = (op, *args)
        c.recent = {k: v for k, v in c.recent.items() if v[2] is None or now - v[0] < 10}
        if cid and cid in c.recent:
            _, previous, response = c.recent[cid]
            if signature != previous:
                return reply(False, "같은 요청 ID에 다른 명령을 사용할 수 없습니다")
            if response is not None:
                hub.send(c, response)
            return
        # The developer panel reuses the normal Open/Lock messages for endpoint jogs.
        serial_op = op
        serial_args = args
        if c.armed and op in {"UNLOCK", "LOCK"}:
            serial_op = "SERVO"
            serial_args = [90 if op == "UNLOCK" else 0, "BEEP"]
        if serial_op in MOTION_OPS and serial_op != "SERVO" and bridge.busy:
            return reply(False, "다른 명령 처리 중")
        if cid:
            c.recent[cid] = (now, signature, None)
        label = " ".join([op, *map(str, args)])
        store.add("REMOTE", "cmd", label, None, c.user, c.ip)
        t0 = time.monotonic()
        try:
            r = await bridge.command(serial_op, *serial_args)
            ok, text = r["ok"], r["msg"]
            if text == "ERR_STALE":
                text = "구동 명령 유효 시간 초과 · 다시 요청해 주세요"
        except CommandError as e:
            r, ok, text = {}, False, str(e)
        res = {"t": "res", "id": cid, "op": op, "ok": ok, "msg": text, "by": c.user,
               "ms": round((time.monotonic() - t0) * 1000), "rtt_ms": r.get("rtt_ms"),
               "raw": r.get("raw"), "ts": time.time()}
        if cid:
            c.recent[cid] = (time.monotonic(), signature, res)
        hub.broadcast(res)
        store.add("REMOTE", "res", f"{label} → {text}", ok, c.user, c.ip, r.get("raw"))
        if ok and serial_op in ("UNLOCK", "LOCK"):
            notifier.push("잠금 해제 · 원격" if op == "UNLOCK" else "잠금 · 원격")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin and urlparse(origin).netloc != ws.headers.get("host"):
            await ws.close(code=4403)                  # 다른 사이트에서 연 연결 차단
            return
        user = (ws.session.get("user") if "session" in ws.scope else None) or anon
        if not user:
            await ws.close(code=4401)
            return
        await ws.accept()
        ip = client_ip(ws)
        c = Client(ws, user, ip)
        await hub.add(c)
        hub.send(c, {"t": "hello", "user": user, "via": via_of(ip), "version": __version__,
                     "tlm": state["tlm"], "link": bridge.link.up, "baud": settings.baud,
                     "counters": bridge.counters.as_dict(), "serial_rtt_ms": bridge.link.serial_rtt_ms,
                     "camera": camera.available, "hardware_test": settings.hardware_test,
                     "simulation": dict(simulation), "login": settings.login_required, "ts": time.time()})
        try:
            while True:
                try:
                    msg = await ws.receive_json()
                except (ValueError, KeyError):
                    continue
                if not isinstance(msg, dict):
                    continue
                t = msg.get("t")
                if t == "ping":
                    hub.send(c, {"t": "pong", "ts": msg.get("ts"), "server_ts": time.time()})
                elif t == "arm":
                    c.armed = bool(msg.get("on"))
                    store.add("AUTH", "auth", "개발자 제어 " + ("허용" if c.armed else "해제"), True, user, ip)
                    hub.send(c, {"t": "armed", "on": c.armed})
                elif t == "cmd":
                    asyncio.create_task(handle_cmd(c, msg))
        except WebSocketDisconnect:
            pass
        except Exception as e:
            log.warning("WebSocket 오류: %s", type(e).__name__)
        finally:
            hub.remove(c)

    return app
