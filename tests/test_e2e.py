"""통합 시험: SIL 시뮬레이터(펌웨어 코어) ↔ 서버(시리얼 브리지) ↔ WebSocket 클라이언트"""
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from server.app import create_app
from server.auth import hash_password
from server.config import Settings
from server.rfid_test import RfidTest

PW = "test-pass-1234"

@pytest.fixture(autouse=True)
def isolate_physical_reader(monkeypatch):
    monkeypatch.setattr(RfidTest, "start", lambda self: None)
    monkeypatch.setattr(RfidTest, "stop", lambda self: None)


def make_app(tmp_path, port, login=True):
    s = Settings(serial_port=port, secret_key="x" * 32, admin_user="admin", login_required=login,
                 admin_pass_hash=hash_password(PW, 1000), db_path=str(tmp_path / "rdl.db"),
                 camera="none", cookie_secure=False, boot_wait_s=0.5, ping_interval_s=1.0)
    return create_app(s)


def wait(ws, pred, timeout=5.0, seen=None):
    end = time.time() + timeout
    while time.time() < end:
        m = ws.receive_json()
        if seen is not None:
            seen.append(m)
        if pred(m):
            return m
    raise AssertionError("시간 내 메시지 없음")


def test_auth_required(sim, tmp_path):
    with TestClient(make_app(tmp_path, sim.port)) as c:
        assert c.get("/api/health").status_code == 401
        assert c.get("/", follow_redirects=False).status_code == 303
        r = c.post("/login", data={"username": "admin", "password": "wrong"}, follow_redirects=False)
        assert r.headers["location"] == "/login?e=1"
        for _ in range(5):
            c.post("/login", data={"username": "admin", "password": "wrong"}, follow_redirects=False)
        r = c.post("/login", data={"username": "admin", "password": PW}, follow_redirects=False)
        assert r.headers["location"] == "/login?e=locked"   # 5회 실패 후 차단


def test_no_login_mode_opens_twin_directly(sim, tmp_path):
    # DCR-002: 로그인을 끄면(기본) 주소를 열자마자 트윈 화면, WebSocket·API도 바로 사용
    with TestClient(make_app(tmp_path, sim.port, login=False), client=("127.0.0.1", 50000)) as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200 and "RDL" in r.text
        assert c.get("/login", follow_redirects=False).headers["location"] == "/"
        assert c.get("/api/health").status_code == 200
        with c.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["t"] == "hello" and hello["login"] is False and hello["user"] == "web"
            wait(ws, lambda m: m["t"] == "tlm")
            ws.send_json({"t": "cmd", "id": "n1", "op": "UNLOCK"})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "n1")
            assert res["ok"] and res["by"] == "web"
            # 개발자 명령 인터록은 로그인과 관계없이 유지
            ws.send_json({"t": "cmd", "id": "n2", "op": "SERVO", "arg": 30})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "n2")
            assert not res["ok"] and "인터록" in res["msg"]


def test_no_login_rejects_non_loopback_binding(tmp_path):
    settings = Settings(host="0.0.0.0", db_path=str(tmp_path / "rdl.db"))
    with pytest.raises(ValueError, match="루프백"):
        create_app(settings)


def test_no_login_proxy_guard_checks_peer_and_optional_serve_identity(tmp_path):
    settings = Settings(secret_key="test-session", db_path=str(tmp_path / "rdl.db"),
                        tailscale_identity_required=True, camera="none")
    app = create_app(settings)
    proxy_headers = {"x-forwarded-for": "127.0.0.1", "tailscale-user-login": "tester@example.test"}
    lan = TestClient(app, client=("192.0.2.10", 50000))
    for path in ("/", "/api/logs", "/stream.mjpg", "/healthz"):
        assert lan.get(path, headers=proxy_headers).status_code == 403
    with pytest.raises(WebSocketDisconnect) as rejected:
        with lan.websocket_connect("/ws", headers=proxy_headers):
            pytest.fail("direct peer must be rejected")
    assert rejected.value.code == 4403

    local = TestClient(app, client=("::1", 50000))
    assert local.get("/healthz").status_code == 200
    assert local.get("/").status_code == 403
    assert local.get("/", headers=proxy_headers).status_code == 200
    with pytest.raises(WebSocketDisconnect) as missing_identity:
        with local.websocket_connect("/ws"):
            pytest.fail("missing Serve identity must be rejected")
    assert missing_identity.value.code == 4403
    with local.websocket_connect("/ws", headers=proxy_headers) as ws:
        assert ws.receive_json()["login"] is False


def test_twin_control_flow(sim, tmp_path):
    with TestClient(make_app(tmp_path, sim.port)) as c:
        r = c.post("/login", data={"username": "admin", "password": PW}, follow_redirects=False)
        assert r.headers["location"] == "/"
        with c.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["t"] == "hello" and hello["baud"] == 115200 and hello["login"] is True
            wait(ws, lambda m: m["t"] == "tlm")

            # 원격 열기 → 서보 중간 각도 텔레메트리 → RES "문 열림"
            ws.send_json({"t": "cmd", "id": "a1", "op": "UNLOCK"})
            seen = []
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "a1", seen=seen)
            assert res["ok"] and res["msg"] == "문 열림", res
            mids = [m["servo"] for m in seen if m["t"] == "tlm" and 0 < m["servo"] < 90]
            assert mids, "서보 램프 중간 각도가 트윈으로 전달되어야 함"
            assert any(m["t"] == "raw" and m["dir"] == "tx" and "UNLOCK" in m["raw"] for m in seen)
            ws.send_json({"t": "cmd", "id": "a1", "op": "UNLOCK"})
            seen = []
            repeated = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "a1", seen=seen)
            assert repeated == res
            assert not any(m["t"] == "raw" and m["dir"] == "tx" and "UNLOCK" in m["raw"] for m in seen)

            # 문짝 열림(리드 스위치) → 이벤트, 잠금 거부
            sim.send("door open")
            wait(ws, lambda m: m["t"] == "evt" and m["msg"] == "문짝 열림")
            ws.send_json({"t": "cmd", "id": "a2", "op": "LOCK"})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "a2")
            assert not res["ok"] and res["msg"] == "문짝 열림"

            # 문짝 닫힘 → 2 s 뒤 자동 잠금
            sim.send("door close")
            wait(ws, lambda m: m["t"] == "evt" and m["msg"] == "문짝 닫힘")
            wait(ws, lambda m: m["t"] == "evt" and m["src"] == "AUTO" and m["msg"] == "문 닫힘", timeout=13)

            # 개발자 제어: 인터록 없으면 거부, 켜면 동작
            ws.send_json({"t": "cmd", "id": "d1", "op": "SERVO", "arg": 45})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "d1")
            assert not res["ok"] and "인터록" in res["msg"]
            ws.send_json({"t": "arm", "on": True})
            wait(ws, lambda m: m["t"] == "armed" and m["on"])
            sim.send("door open")
            wait(ws, lambda m: m["t"] == "tlm" and m["door_open"])
            ws.send_json({"t": "cmd", "id": "d2", "op": "SERVO", "arg": 45})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "d2")
            assert res["ok"] and res["msg"] == "45"

            # 현장 키패드 (시뮬레이터 입력) → 이벤트
            ws.send_json({"t": "cmd", "id": "a3", "op": "LOCK"})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "a3")
            assert res["ok"] and res["msg"] == "0"
            sim.send("key 1234#")
            wait(ws, lambda m: m["t"] == "key" and m["key"] == "1")
            wait(ws, lambda m: m["t"] == "evt" and m["src"] == "KEYPAD" and m["msg"] == "문 열림", timeout=5)

            # 지연 측정
            ws.send_json({"t": "ping", "ts": 1.0})
            wait(ws, lambda m: m["t"] == "pong" and m["ts"] == 1.0)

        time.sleep(0.3)
        logs = c.get("/api/logs?limit=200").json()
        msgs = [r["msg"] for r in logs]
        assert all(r["src"] != "KEYPRESS" for r in logs)
        assert any("UNLOCK" in m and "문 열림" in m for m in msgs)
        assert any(m == "문짝 열림" for m in msgs)
        h = c.get("/api/health").json()
        assert h["serial"]["link_up"] and h["serial"]["baud"] == 115200
        csv = c.get("/api/logs.csv")
        assert csv.status_code == 200 and "문 열림" in csv.text


def test_command_timeout_when_uno_silent(tmp_path, sim):
    # 현장장치가 준비 응답을 보내지 않으면 구동 프레임을 전송하지 않는다.
    import os
    import signal
    with TestClient(make_app(tmp_path, sim.port)) as c:
        c.post("/login", data={"username": "admin", "password": PW})
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()
            wait(ws, lambda m: m["t"] == "tlm")
            os.kill(sim.pid, signal.SIGSTOP)
            try:
                ws.send_json({"t": "cmd", "id": "t1", "op": "UNLOCK"})
                res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "t1", timeout=8)
                assert not res["ok"] and "구동 명령 미전송" in res["msg"]
            finally:
                os.kill(sim.pid, signal.SIGCONT)
        assert c.get("/api/health").json()["counters"]["timeouts"] >= 1


def test_delayed_serial_unlock_does_not_run_after_simulator_resumes(sim):
    import os
    import signal

    import serial

    from server.proto import encode

    with serial.Serial(sim.port, 115200, timeout=0.1) as port:
        def expect(marker):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                line = port.readline()
                if marker in line:
                    return line
            raise AssertionError(f"Missing serial response: {marker!r}")

        port.write(encode("CMD,700,LEASE,01234567"))
        expect(b"RES,700,LEASE,OK,READY")
        os.kill(sim.pid, signal.SIGSTOP)
        try:
            port.write(encode("CMD,701,UNLOCK,01234567"))
            time.sleep(1.7)
        finally:
            os.kill(sim.pid, signal.SIGCONT)
        expect(b"RES,701,UNLOCK,ERR,ERR_STALE")
        expect(b"F=0,L=1,S=0")
