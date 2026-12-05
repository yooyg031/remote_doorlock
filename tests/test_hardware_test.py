import time
from threading import Event

import pytest
from starlette.testclient import TestClient

from server.auth import hash_password
from server.config import Settings
from server.rfid_test import Rc522, RfidTest, parse_allowed_uids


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


@pytest.mark.parametrize("uid", [bytes(range(size)) for size in (4, 7, 10)])
def test_rc522_selects_complete_uid_and_checks_crc(monkeypatch, uid):
    reader = Rc522(None)
    assert reader._crc_a(b"\x50\x00") == b"\x57\xCD"
    requests = iter((0x93, 0x95, 0x97))
    responses = {}
    remaining = uid
    while remaining:
        level = next(requests)
        cascade = len(remaining) > 4
        body = b"\x88" + remaining[:3] if cascade else remaining
        remaining = remaining[3:] if cascade else b""
        part = body + bytes((body[0] ^ body[1] ^ body[2] ^ body[3],))
        select = bytes((level, 0x70)) + part
        sak = bytes((0x04 if cascade else 0x08,))
        responses[bytes((level, 0x20))] = part
        responses[select + reader._crc_a(select)] = sak + reader._crc_a(sak)
    monkeypatch.setattr(reader, "_exchange", responses.get)
    assert reader.read_uid() == uid.hex().upper()
    responses[next(reversed(responses))] = b"\x08\x00\x00"
    assert reader.read_uid() is None


def test_rfid_uid_configuration_rejects_invalid_values():
    assert parse_allowed_uids(" 0123abcd, 01020304050607 ") == {"0123ABCD", "01020304050607"}
    assert not parse_allowed_uids(" ")
    with pytest.raises(ValueError):
        parse_allowed_uids("0123XYZ0")


def test_normal_rfid_only_sends_unlock_for_registered_uid(tmp_path, monkeypatch):
    from server.app import create_app
    from server.bridge import SerialBridge
    from server.store import Store

    events = []
    commands = []
    completed = Event()

    def capture(self, src, kind, msg, ok=None, *args, **kwargs):
        if src == "RFID":
            events.append((kind, msg, ok))
            completed.set()

    async def start(self):
        self.link.up = True

    async def command(self, op, *args):
        commands.append(op)
        return {"ok": True}

    def start_reader(self):
        taps.append(self._on_present)

    taps = []
    monkeypatch.setattr(Store, "add", capture)
    monkeypatch.setattr(SerialBridge, "start", start)
    monkeypatch.setattr(SerialBridge, "command", command)
    monkeypatch.setattr(RfidTest, "start", start_reader)
    monkeypatch.setattr(RfidTest, "stop", lambda self: None)
    settings = Settings(rfid_allowed_uids="01020304", secret_key="test-session", camera="none",
                        db_path=str(tmp_path / "test.db"))
    with TestClient(create_app(settings)):
        taps[0]("01020305")
        assert completed.wait(2)
        assert not commands
        completed.clear()
        taps[0]("01020304")
        assert completed.wait(2)
        assert commands == ["UNLOCK"]
    assert [event[2] for event in events] == [False, True]
    assert all("01020304" not in event[1] for event in events)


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
