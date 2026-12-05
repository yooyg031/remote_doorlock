"""RC522 commissioning over SPI0 CE0 (BCM25 reset). Only reads ATQA."""
from __future__ import annotations

import time
from threading import Event, Thread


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
        self.write(self.COMMAND, 0)
        self.write(self.IRQ, 0x7F)
        self.write(self.FIFO_LEVEL, 0x80)
        self.write(self.FIFO_DATA, 0x26)  # REQA (7 bits)
        self.write(self.FRAMING, 0x07)
        self.write(self.COMMAND, 0x0C)    # Transceive
        self.write(self.FRAMING, 0x87)
        try:
            until = time.monotonic() + 0.040
            while time.monotonic() < until:
                irq = self.read(self.IRQ)
                if irq & 0x20:             # RxIRq
                    return (not self.read(self.ERROR) & 0x1F
                            and self.read(self.FIFO_LEVEL) == 2
                            and self.read(self.CONTROL) & 0x07 == 0)
                if irq & 0x03:             # error or transceiver timeout
                    return False
                time.sleep(0.001)
            raise RuntimeError("RC522 수신 타이머 무응답. SPI 배선과 전원을 확인하세요.")
        finally:
            self.write(self.FRAMING, 0x07)
            self.write(self.COMMAND, 0)


class RfidTest:
    def __init__(self, on_present=None):
        self._on_present = on_present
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
                        self._on_present()
                    held = True
                elif held:
                    misses += 1
                    if misses >= 2:
                        held = False
                self._stop.wait(0.25)
        finally:
            try:
                spi.close()
            finally:
                if gpio_ready:
                    gpio.output(reset, gpio.LOW)
                    gpio.cleanup(reset)
