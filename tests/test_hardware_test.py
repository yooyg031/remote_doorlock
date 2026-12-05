import asyncio
import sys
import time
from threading import Event
from types import SimpleNamespace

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


def test_rfid_retries_a_failed_read_and_reports_once_per_presentation(monkeypatch):
    card_states = iter([True, True, True, False, False, True, True, True, True])
    uid_reads = iter([None, "01020304", None, None, None])
    seen = []
    reader = RfidTest(seen.append, read_uid=True)
    spi = SimpleNamespace(open=lambda *_: None, close=lambda: None)
    gpio = SimpleNamespace(BCM=0, OUT=0, LOW=0, HIGH=1, setmode=lambda *_: None,
                           setup=lambda *_, **__: None, output=lambda *_: None, cleanup=lambda *_: None)
    monkeypatch.setitem(sys.modules, "RPi", SimpleNamespace(GPIO=gpio))
    monkeypatch.setitem(sys.modules, "RPi.GPIO", gpio)
    monkeypatch.setitem(sys.modules, "spidev", SimpleNamespace(SpiDev=lambda: spi))
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(Rc522, "initialize", lambda self: 0x92)
    monkeypatch.setattr(Rc522, "read_uid", lambda self: next(uid_reads))

    def detect(self):
        result = next(card_states, None)
        if result is None:
            reader._stop.set()
        return bool(result)

    monkeypatch.setattr(Rc522, "detect", detect)
    monkeypatch.setattr(reader._stop, "wait", lambda _: None)
    reader._poll()
    assert seen == ["01020304", None]


def test_bridge_ignores_mismatched_responses_and_cancels_requests_on_reconnect(monkeypatch):
    from server.bridge import CommandError, SerialBridge
    from server.proto import encode

    async def run():
        bridge = SerialBridge("test", 115200, lambda _: None)
        bridge._loop = asyncio.get_running_loop()
        bridge._cmd_lock = asyncio.Lock()
        bridge._ready = asyncio.Event()
        bridge._ready.set()
        bridge.link.port_open = True
        written = asyncio.Event()
        monkeypatch.setattr(bridge, "_write", lambda *_, **__: written.set())

        first = asyncio.create_task(bridge.command("PING"))
        await written.wait()
        seq = bridge._pending.seq
        bridge._on_line(encode(f"RES,{seq:03d},LOCK,OK,test"), time.monotonic())
        assert not bridge._pending.fut.done()
        bridge._on_line(encode(f"RES,{seq:03d},PING,OK,test"), time.monotonic())
        assert (await first)["ok"]

        async with bridge._cmd_lock:
            queued = asyncio.create_task(bridge.command("UNLOCK"))
            await asyncio.sleep(0)
            bridge._port_epoch += 1
            written.clear()
        with pytest.raises(CommandError, match="기존 요청 취소"):
            await queued
        assert not written.is_set()

    asyncio.run(run())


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
    settings = Settings(rfid_allowed_uids="01020304", login_required=True, secret_key="test-session", camera="none",
                        db_path=str(tmp_path / "test.db"), cookie_secure=False,
                        admin_pass_hash=hash_password("test-only", 1))
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").status_code == 401
        client.post("/login", data={"username": "admin", "password": "test-only"})
        taps[0]("01020305")
        assert completed.wait(2)
        assert not commands
        completed.clear()
        taps[0]("01020304")
        assert completed.wait(2)
        assert commands == ["UNLOCK"]
        rfid = client.get("/api/health").json()["rfid"]
        assert rfid["enabled"] and rfid["last_result"]["code"] == "commanded"
        assert "01020304" not in str(rfid)
    assert [event[2] for event in events] == [False, True]
    assert all("01020304" not in event[1] for event in events)


def test_dashboard_and_rfid_route_require_login(tmp_path, monkeypatch):
    from server.app import create_app

    monkeypatch.setattr(RfidTest, "start", lambda self: None)
    monkeypatch.setattr(RfidTest, "stop", lambda self: None)
    settings = Settings(hardware_test=True, login_required=True, secret_key="test-session", cookie_secure=False,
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
