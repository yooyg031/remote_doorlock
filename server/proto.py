"""RDL 시리얼 프레임 (펌웨어 proto.cpp와 같은 규약)

프레임: '@' + body + '*' + XOR 체크섬(HEX 2자리) + LF,  UTF-8,  최대 80 B
Frame bit 전송 순서: '@'부터 LF까지 1바이트씩, 각 바이트는 Start(0) → D0(LSB)…D7(MSB) → Stop(1) (8N1)
"""
from __future__ import annotations

FRAME_MAX = 80
KINDS = {"CMD", "RES", "EVT", "TLM"}


class FrameError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code


def checksum(body: bytes) -> int:
    c = 0
    for b in body:
        c ^= b
    return c


def encode(body: str) -> bytes:
    if any(ch in body for ch in "@*\n"):
        raise FrameError("FIELD", body)
    b = body.encode("utf-8")
    frame = b"@" + b + b"*" + f"{checksum(b):02X}".encode() + b"\n"
    if len(frame) > FRAME_MAX:
        raise FrameError("LEN", str(len(frame)))
    return frame


def decode(line: bytes) -> list[str]:
    """한 줄(LF 제외 가능)을 필드 목록으로. 실패 시 FrameError."""
    if len(line) > FRAME_MAX:
        raise FrameError("LEN", str(len(line)))
    line = line.rstrip(b"\r\n")
    if not line.startswith(b"@") or line.count(b"*") != 1:
        raise FrameError("FORMAT", repr(line[:20]))
    body, cs = line[1:].split(b"*")
    if len(cs) != 2:
        raise FrameError("FORMAT", "checksum length")
    try:
        rx = int(cs, 16)
    except ValueError as e:
        raise FrameError("FORMAT", "checksum hex") from e
    if rx != checksum(body):
        raise FrameError("CHECKSUM", f"rx={rx:02X} calc={checksum(body):02X}")
    fields = body.decode("utf-8", errors="replace").split(",")
    if fields[0] not in KINDS or len(fields) < 3:
        raise FrameError("FORMAT", fields[0])
    return fields


FSM_NAMES = ["LOCKED", "UNLOCKING", "UNLOCKED", "LOCKING", "LOCKOUT", "MANUAL"]


def parse_tlm(fields: list[str]) -> dict:
    """['TLM','228','F=2','L=0',...] → {'seq':228,'fsm':'UNLOCKED','locked':0,'servo':63,...}"""
    kv = {}
    for f in fields[2:]:
        if "=" in f:
            k, v = f.split("=", 1)
            try:
                kv[k] = int(v)
            except ValueError:
                kv[k] = v
    f = kv.get("F", 0)
    return {
        "seq": int(fields[1]),
        "fsm": FSM_NAMES[f] if isinstance(f, int) and 0 <= f < len(FSM_NAMES) else str(f),
        "locked": kv.get("L", 1),
        "servo": kv.get("S", 0),
        "door_open": kv.get("R", 0),
        "dist": kv.get("D", 999),
        "keys": kv.get("K", 0),
        "fails": kv.get("N", 0),
        "relock_s": kv.get("T", 0),
        "relock_wait": kv.get("W", 0),
        "led_g": kv.get("G", 0),
        "led_r": kv.get("E", 0),
        "buzzer": kv.get("B", 0),
    }
