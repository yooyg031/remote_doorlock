import pytest

from server import proto


def test_encode_matches_firmware():
    # 펌웨어 단위시험과 같은 기대값 — 양쪽 구현이 같은 체크섬을 내는지 확인
    assert proto.encode("CMD,012,UNLOCK") == b"@CMD,012,UNLOCK*69\n"


def test_roundtrip_korean():
    f = proto.encode("RES,012,UNLOCK,OK,문 열림")
    assert proto.decode(f) == ["RES", "012", "UNLOCK", "OK", "문 열림"]
    assert "문 열림".encode() == bytes.fromhex("EB AC B8 20 EC 97 B4 EB A6 BC")


@pytest.mark.parametrize("line,code", [
    (b"@CMD,012,UNLOCK*68\n", "CHECKSUM"),
    (b"CMD,012,UNLOCK*69\n", "FORMAT"),
    (b"@CMD,012,UNLOCK\n", "FORMAT"),
    (b"@" + b"A" * 100 + b"*00\n", "LEN"),
    (b"@XYZ,001,A*" + f"{proto.checksum(b'XYZ,001,A'):02X}".encode() + b"\n", "FORMAT"),
])
def test_bad_frames(line, code):
    with pytest.raises(proto.FrameError) as e:
        proto.decode(line)
    assert e.value.code == code


def test_parse_tlm():
    f = proto.decode(proto.encode("TLM,228,F=2,L=0,S=63,R=1,D=142,K=0,N=0,T=9,G=1,E=0,B=0"))
    t = proto.parse_tlm(f)
    assert t["fsm"] == "UNLOCKED" and t["servo"] == 63 and t["door_open"] == 1 and t["relock_s"] == 9


def test_frame_bit_order_doc():
    # '@' = 0x40 → LSB 먼저: 0,0,0,0,0,0,1,0
    bits = [(0x40 >> i) & 1 for i in range(8)]
    assert bits == [0, 0, 0, 0, 0, 0, 1, 0]
