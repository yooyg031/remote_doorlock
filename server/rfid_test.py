"""RC522 presence and ISO 14443-A UID selection over SPI0 CE0."""
from __future__ import annotations

import re
import time
from queue import Empty, Queue
from threading import Event, Thread


def parse_allowed_uids(value: str) -> frozenset[str]:
    if not value.strip():
        return frozenset()
    uids = frozenset(item.strip().upper() for item in value.split(","))
    if any(len(uid) not in (8, 14, 20) or not re.fullmatch(r"[0-9A-F]+", uid) for uid in uids):
        raise ValueError("RDL_RFID_ALLOWED_UIDS에는 4·7·10바이트 카드 UID를 16진수로 입력하세요.")
    return uids


class Rc522:
    COMMAND = 0x01
    IRQ = 0x04
    ERROR = 0x06
    FIFO_DATA = 0x09
    FIFO_LEVEL = 0x0A
    CONTROL = 0x0C
    FRAMING = 0x0D
    TX_CONTROL = 0x14
    VERSION = 0x37

    def __init__(self, spi):
        self.spi = spi

    def read(self, reg: int) -> int:
        return self.spi.xfer2([0x80 | (reg << 1), 0])[1]

    def write(self, reg: int, value: int):
        self.spi.xfer2([reg << 1, value])

    def initialize(self) -> int:
        version = self.read(self.VERSION)
        if version in (0x00, 0xFF) or self.read(self.VERSION) != version:
            raise RuntimeError(f"RC522 SPI 응답 불량 (0x{version:02X}). CE0·SPI·전원을 확인하세요.")
        self.write(0x2A, 0x80)  # TMode: start timer after transmission
        self.write(0x2B, 0xA9)  # TPrescaler: ~40 kHz timer clock
        self.write(0x2C, 0)
        self.write(0x2D, 0xE0)  # TReload: ~5.6 ms
        self.write(0x15, 0x40)  # TxASK: force 100% ASK
        self.write(0x11, 0x3D)  # Mode: ISO 14443-A CRC preset
        return version

    def detect(self) -> bool:
        # Cycle the field so a card already in READY can respond to the next REQA.
        tx = self.read(self.TX_CONTROL)
        self.write(self.TX_CONTROL, tx & ~0x03)
        time.sleep(0.010)
        self.write(self.TX_CONTROL, tx | 0x03)
        time.sleep(0.006)
        return self._exchange(b"\x26", 7) is not None

    def _exchange(self, data: bytes, bits: int = 0) -> bytes | None:
        self.write(self.COMMAND, 0)
        self.write(self.IRQ, 0x7F)
        self.write(self.FIFO_LEVEL, 0x80)
        for value in data:
            self.write(self.FIFO_DATA, value)
        self.write(self.FRAMING, bits)
        self.write(self.COMMAND, 0x0C)    # Transceive
        self.write(self.FRAMING, 0x80 | bits)
        try:
            until = time.monotonic() + 0.040
            while time.monotonic() < until:
                irq = self.read(self.IRQ)
                if irq & 0x20:             # RxIRq
                    if self.read(self.ERROR) or self.read(self.CONTROL) & 0x07:
                        return None
                    length = self.read(self.FIFO_LEVEL)
                    if bits == 7 and length != 2:
                        return None
                    return bytes(self.read(self.FIFO_DATA) for _ in range(length))
                if irq & 0x03:             # error or transceiver timeout
                    return None
                time.sleep(0.001)
            raise RuntimeError("RC522 수신 타이머 무응답. SPI 배선과 전원을 확인하세요.")
        finally:
            self.write(self.FRAMING, bits)
            self.write(self.COMMAND, 0)

    @staticmethod
    def _crc_a(data: bytes) -> bytes:
        crc = 0x6363
        for value in data:
            crc ^= value
            for _ in range(8):
                crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
        return crc.to_bytes(2, "little")

    def read_uid(self) -> str | None:
        uid = bytearray()
        for level in (0x93, 0x95, 0x97):
            part = self._exchange(bytes((level, 0x20)))
            if not part or len(part) != 5 or (part[0] ^ part[1] ^ part[2] ^ part[3]) != part[4]:
                return None
            select = bytes((level, 0x70)) + part
            sak = self._exchange(select + self._crc_a(select))
            if not sak or len(sak) != 3 or self._crc_a(sak[:1]) != sak[1:]:
                return None
            if not sak[0] & 0x04:
                if level != 0x97 and part[0] == 0x88:
                    return None
                return (bytes(uid) + part[:4]).hex().upper()
            if level == 0x97 or part[0] != 0x88:
                return None
            uid.extend(part[1:4])
        return None


class RfidTest:
    UID_ATTEMPTS = 3

    def __init__(self, on_present=None, read_uid: bool = False):
        self._on_present = on_present
        self._read_uid = read_uid
        self.snapshot = {"version": None, "card": False, "last_card": None, "error": None}
        self._stop = Event()
        self._worker = Thread(target=self._run, name="rdl-rfid-test", daemon=True)

    def start(self):
        self._worker.start()

    def stop(self):
        self._stop.set()
        self._worker.join()

    def _run(self):
        while not self._stop.is_set():
            try:
                self._poll()
            except ImportError:
                self.snapshot = dict(self.snapshot, version=None, card=False,
                                     error="python3-spidev 및 python3-rpi.gpio를 설치하세요.")
                return
            except Exception as exc:
                self.snapshot = dict(self.snapshot, version=None, card=False,
                                     error=f"RFID 오류 · {exc}")
                self._stop.wait(2)

    def _poll(self):
        import RPi.GPIO as gpio
        import spidev

        spi = spidev.SpiDev()
        reset = 25
        gpio_ready = False
        try:
            spi.open(0, 0)
            spi.mode = 0
            spi.max_speed_hz = 1_000_000
            gpio.setmode(gpio.BCM)
            gpio.setup(reset, gpio.OUT, initial=gpio.LOW)
            gpio_ready = True
            time.sleep(0.010)
            gpio.output(reset, gpio.HIGH)
            time.sleep(0.050)
            reader = Rc522(spi)
            version = reader.initialize()
            misses = 0
            held = False
            uid_attempts = 0
            while not self._stop.is_set():
                card = reader.detect()
                self.snapshot = {
                    "version": f"0x{version:02X}", "card": card,
                    "last_card": time.time() if card else self.snapshot["last_card"],
                    "error": None,
                }
                if card:
                    misses = 0
                    if not held and self._on_present is not None:
                        uid = reader.read_uid() if self._read_uid else None
                        uid_attempts += 1
                        if uid is not None or not self._read_uid or uid_attempts >= self.UID_ATTEMPTS:
                            self._on_present(uid)
                            held = True
                else:
                    misses += 1
                    if misses >= 2:
                        held = False
                        uid_attempts = 0
                self._stop.wait(0.25)
        finally:
            try:
                spi.close()
            finally:
                if gpio_ready:
                    gpio.output(reset, gpio.LOW)
                    gpio.cleanup(reset)


if __name__ == "__main__":
    queue: Queue[str] = Queue()
    reader = RfidTest(lambda uid: queue.put(uid) if uid else None, read_uid=True)
    print("RC522에 등록할 카드 한 장을 대세요. 15초 동안 기다립니다.", flush=True)
    reader.start()
    try:
        print(queue.get(timeout=15))
    except Empty:
        raise SystemExit(reader.snapshot["error"] or "15초 동안 읽을 수 있는 카드가 감지되지 않았습니다.")
    finally:
        reader.stop()
