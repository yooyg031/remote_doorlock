"""통합 시험: SIL 시뮬레이터(펌웨어 코어) ↔ 서버(시리얼 브리지) ↔ WebSocket 클라이언트"""
import time

from fastapi.testclient import TestClient

from server.app import create_app
from server.auth import hash_password
from server.config import Settings

PW = "test-pass-1234"


def make_app(tmp_path, port):
    s = Settings(serial_port=port, secret_key="x" * 32, admin_user="admin",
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


def test_twin_control_flow(sim, tmp_path):
    with TestClient(make_app(tmp_path, sim.port)) as c:
        r = c.post("/login", data={"username": "admin", "password": PW}, follow_redirects=False)
        assert r.headers["location"] == "/"
        with c.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["t"] == "hello" and hello["baud"] == 115200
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
            ws.send_json({"t": "cmd", "id": "d2", "op": "SERVO", "arg": 45})
            res = wait(ws, lambda m: m["t"] == "res" and m.get("id") == "d2")
            assert res["ok"] and res["msg"] == "45"

            # 현장 키패드 (시뮬레이터 입력) → 이벤트
            ws.send_json({"t": "cmd", "id": "a3", "op": "LOCK"})
            wait(ws, lambda m: m["t"] == "res" and m.get("id") == "a3")
            sim.send("key 1234#")
            wait(ws, lambda m: m["t"] == "evt" and m["src"] == "KEYPAD" and m["msg"] == "문 열림", timeout=5)

            # 지연 측정
            ws.send_json({"t": "ping", "ts": 1.0})
            wait(ws, lambda m: m["t"] == "pong" and m["ts"] == 1.0)

        time.sleep(0.3)
        logs = c.get("/api/logs?limit=200").json()
        msgs = [r["msg"] for r in logs]
        assert any("UNLOCK" in m and "문 열림" in m for m in msgs)
        assert any(m == "문짝 열림" for m in msgs)
        h = c.get("/api/health").json()
        assert h["serial"]["link_up"] and h["serial"]["baud"] == 115200
        csv = c.get("/api/logs.csv")
        assert csv.status_code == 200 and "문 열림" in csv.text


def test_command_timeout_when_uno_silent(tmp_path, sim):
    # 시뮬레이터를 멈추면(현장장치 무응답) 1회 재전송 후 실패 응답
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
                assert not res["ok"] and "실행 결과 미확인" in res["msg"]
            finally:
                os.kill(sim.pid, signal.SIGCONT)
        assert c.get("/api/health").json()["counters"]["retries"] >= 1
