"""시스템 ICD 배선표(tools/breadboard.py)와 펌웨어 핀 정의(config.h)가 일치하는지 확인"""
import re
from pathlib import Path

from tools.breadboard import BOARD, PARTS, SIGNALS

ROOT = Path(__file__).resolve().parents[1]


def config_pins() -> dict[str, str]:
    text = (ROOT / "firmware" / "rdl_door" / "config.h").read_text(encoding="utf-8")
    return dict(re.findall(r"#define\s+(PIN_[A-Z0-9_]+)\s+(A?\d+)\b", text))


def test_signals_match_config():
    pins = config_pins()
    for wid, name, uno, macro, *_ in SIGNALS:
        expect = uno[1:] if uno.startswith("D") else uno
        assert pins.get(macro) == expect, f"{wid} {name}: ICD {uno} ≠ config.h {macro}={pins.get(macro)}"


def test_no_pin_or_row_reused():
    unos = [s[2] for s in SIGNALS]
    rows = [s[5] for s in SIGNALS] + [b[1] for b in BOARD]
    assert len(unos) == len(set(unos)), "아두이노 핀 중복"
    assert len(rows) == len(set(rows)), "브레드보드 행 중복"
    assert "D0" not in unos and "D1" not in unos, "D0/D1은 USB 시리얼 전용"


def test_part_rows_cover_signals():
    covered = {r for _, r0, r1, _ in PARTS for r in range(r0, r1 + 1)}
    for s in SIGNALS:
        assert s[5] in covered, f"{s[0]} {s[5]}행에 꽂힌 부품 없음"
    for b in BOARD:
        assert b[1] in covered, f"{b[0]} {b[1]}행에 꽂힌 부품 없음"
