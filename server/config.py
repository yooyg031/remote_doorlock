"""설정: .env 파일 → 환경변수(RDL_*) 순으로 덮어쓴다. 비밀값은 코드에 두지 않는다."""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field, fields
from pathlib import Path


@dataclass
class Settings:
    serial_port: str = "/dev/ttyACM0"
    baud: int = 115200
    host: str = "127.0.0.1"          # tailscale serve가 앞단에서 HTTPS로 노출
    port: int = 8000
    secret_key: str = ""
    login_required: bool = False     # DCR-002: 기본은 로그인 없이 바로 트윈. true면 로그인 화면 사용
    tailscale_identity_required: bool = False  # 무로그인 모드에서 Serve 사용자 헤더 요구
    admin_user: str = "admin"
    admin_pass_hash: str = ""        # python -m server.passwd 로 생성
    telegram_token: str = ""
    telegram_chat_id: str = ""
    db_path: str = "data/rdl.db"
    camera: str = "auto"             # auto | picamera2 | none
    vision_mode: str = "hog"         # VISION-01: hog | face | face+hog (비교 시험 전까지 hog 유지)
    vision_face: str = "auto"        # auto(YuNet→Haar) | yunet | haar
    vision_model: str = ""           # YuNet ONNX 경로. 비우면 models/face_detection_yunet_2023mar.onnx
    vision_hog_frames: int = 0       # HOG 단독 검출 연속 프레임 수. 0이면 방식별 기본값
    vision_hold_s: float = -1.0      # 마지막 검출 뒤 '있음' 유지 시간. 음수면 방식별 기본값
    hardware_test: bool = False
    cookie_secure: bool = True       # HTTPS(tailscale serve) 기준. 로컬 http 시험 때만 false
    cmd_timeout_s: float = 2.0
    ping_interval_s: float = 5.0
    boot_wait_s: float = 3.0
    extra: dict = field(default_factory=dict)


def is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_settings(env_file: str | os.PathLike = ".env", **override) -> Settings:
    raw = _parse_env_file(Path(env_file))
    raw.update({k: v for k, v in os.environ.items() if k.startswith("RDL_")})
    s = Settings()
    for f in fields(Settings):
        if f.name == "extra":
            continue
        key = "RDL_" + f.name.upper()
        if key in raw:
            cur = getattr(s, f.name)
            val = raw[key]
            if isinstance(cur, bool):
                setattr(s, f.name, val.lower() in ("1", "true", "yes", "on"))
            elif isinstance(cur, int):
                setattr(s, f.name, int(val))
            elif isinstance(cur, float):
                setattr(s, f.name, float(val))
            else:
                setattr(s, f.name, val)
    for k, v in override.items():
        setattr(s, k, v)
    if not s.secret_key:
        raise RuntimeError("RDL_SECRET_KEY가 비어 있습니다. .env에 설정하세요 (.env.example 참고).")
    if s.login_required and not s.admin_pass_hash:
        raise RuntimeError("RDL_ADMIN_PASS_HASH가 비어 있습니다. 'python -m server.passwd'로 만드세요.")
    return s
