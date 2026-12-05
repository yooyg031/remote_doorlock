import time

from starlette.testclient import TestClient

from server.auth import hash_password
from server.config import Settings
from server.rfid_test import Rc522, RfidTest


class FakeSpi:
    def __init__(self):
        self.registers = {Rc522.VERSION: 0x92}
        self.response = False
        self.writes = []

    def xfer2(self, payload):
        address, value = payload
        register = (address & 0x7F) >> 1
        if address & 0x80:
            if register == Rc522.IRQ:
                return [0, 0x20 if self.response else 0x01]
            if register == Rc522.FIFO_LEVEL:
                return [0, 2]
            return [0, self.registers.get(register, 0)]
        self.registers[register] = value
        self.writes.append((register, value))
        return [0, 0]


def test_rf_probe_reads_version_and_detects_atqa(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)
    spi = FakeSpi()
    reader = Rc522(spi)
    assert reader.initialize() == 0x92
    assert not reader.detect()
    spi.response = True
    assert reader.detect()
    spi.registers[Rc522.ERROR] = 0x08
    assert not reader.detect()
    assert (Rc522.FIFO_DATA, 0x26) in spi.writes
    assert spi.registers[Rc522.COMMAND] == 0


def test_dashboard_and_rfid_route_require_login(tmp_path, monkeypatch):
    from server.app import create_app

    monkeypatch.setattr(RfidTest, "start", lambda self: None)
    monkeypatch.setattr(RfidTest, "stop", lambda self: None)
    settings = Settings(hardware_test=True, secret_key="test-session", cookie_secure=False,
                        admin_pass_hash=hash_password("test-only", 1), camera="none",
                        db_path=str(tmp_path / "test.db"), serial_port=str(tmp_path / "missing-uno"))
    app = create_app(settings)
    with TestClient(app, follow_redirects=False) as client:
        assert client.get("/api/hardware-test").status_code == 401
        assert client.post("/login", data={"username": "admin", "password": "test-only"}).status_code == 303
        page = client.get("/").text
        assert "simulationControls" in page
        assert "testStart" not in page
        assert client.get("/api/hardware-test").json()["card"] is False
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["hardware_test"] is True
            ws.send_json({"t": "cmd", "id": "test", "op": "SIM", "arg": "START"})
            reply = ws.receive_json()
            assert reply["op"] == "SIM"
            assert reply["ok"] is False
            ws.send_json({"t": "arm", "on": True})
            assert ws.receive_json() == {"t": "armed", "on": True}
            ws.send_json({"t": "cmd", "id": "test-arg", "op": "SIM", "arg": "invalid"})
            assert ws.receive_json()["ok"] is False
