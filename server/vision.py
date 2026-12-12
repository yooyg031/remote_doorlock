"""카메라 방문객 판정 (VISION-01).

MJPEG 프레임 하나를 받아 조명(light)과 사람(person)을 판정한다. 결과는 /api/health의 camera.vision으로 나간다.
- person: True(검출) / False(판정 가능한 화면에서 미검출) / None(저조도·판단 불가)
- 개인 식별·얼굴 등록·특징 벡터 보관·자동 사진 저장·잠금 해제 연동은 하지 않는다. 검출 상자 개수만 쓴다.

판정 방식 (RDL_VISION_MODE)
- hog       : 기존 전신 HOG. 0524fae 동작과 같다(연속 1프레임, 유지 없음). 기본값.
- face      : 얼굴 검출만.
- face+hog  : 얼굴이 보이면 즉시 있음, 얼굴이 없으면 HOG로 보완(HOG 단독 검출은 연속 N프레임 필요).
얼굴 검출기 (RDL_VISION_FACE): auto(YuNet → 안 되면 Haar) | yunet | haar.
YuNet은 OpenCV 4.5.4 이상이 필요하고 버전에 맞는 모델(2022mar/2023mar)을 자동으로 고른다. 로드에 실패하면 Haar, Haar도 없으면 HOG만 쓰고 status에 사유를 남긴다.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("rdl.vision")

MODES = ("hog", "face", "face+hog")
FACES = ("auto", "yunet", "haar")
REPO = Path(__file__).resolve().parent.parent
# YuNet 모델과 OpenCV 버전 (opencv_zoo, MIT). 둘 다 models/에 들어 있다.
# - 2022mar: OpenCV 4.5.4 ~ 4.7 (Raspberry Pi OS Bookworm의 apt OpenCV 4.6 대상). 4.8 이상·5.x에서는 로드 실패.
# - 2023mar: OpenCV 4.8 이상·5.x. 4.6에서는 추론 단계에서 실패(eltwise shape 오류)한다.
YUNET_MIN = (4, 5)
YUNET_MODELS = (((4, 8), "models/face_detection_yunet_2023mar.onnx"),
                ((4, 5), "models/face_detection_yunet_2022mar.onnx"))
HAAR_DIRS = ("/usr/share/opencv4/haarcascades", "/usr/share/opencv/haarcascades")
HAAR_FILE = "haarcascade_frontalface_default.xml"

ANALYZE_W, ANALYZE_H = 320, 240
YUNET_SCORE = 0.7
LIGHT_ON, LIGHT_OFF_MAX, LIGHT_ON_MIN, LIGHT_THRESHOLD = 53, 45, 60, 53   # 기존 조도 히스테리시스 그대로


def cv_version(cv2) -> tuple[int, int]:
    try:
        major, minor = cv2.__version__.split(".")[:2]
        return int(major), int(minor)
    except Exception:
        return 0, 0


class VisionAnalyzer:
    """프레임 판정기. detectors를 넘기면 그것을 쓴다(시험용): {"face": f(bgr, gray)->int, "hog": f(gray)->int}."""

    def __init__(self, mode: str = "hog", face: str = "auto", model_path: str = "",
                 hog_frames: int = 0, hold_s: float = -1.0, cv2=None,
                 detectors: Optional[dict[str, Callable]] = None):
        if mode not in MODES:
            raise ValueError(f"RDL_VISION_MODE는 {MODES} 중 하나여야 합니다: {mode}")
        if face not in FACES:
            raise ValueError(f"RDL_VISION_FACE는 {FACES} 중 하나여야 합니다: {face}")
        self.mode = mode
        # 기본값: hog 모드는 기존과 같게(1프레임, 유지 없음), 얼굴 모드는 HOG 단독 2프레임 연속·1.5 s 유지
        self.hog_frames = hog_frames if hog_frames > 0 else (1 if mode == "hog" else 2)
        self.hold_s = hold_s if hold_s >= 0 else (0.0 if mode == "hog" else 1.5)
        self.notes: list[str] = []
        self.face_kind = "none"
        self._light: Optional[bool] = None
        self._hog_run = 0
        self._last_hit: Optional[float] = None
        if detectors is not None:
            self._face = detectors.get("face")
            self._hog = detectors.get("hog")
            self.face_kind = "test" if self._face else "none"
            self.cv2 = cv2
            return
        if cv2 is None:
            import cv2  # noqa: PLC0415 — Pi에서는 OS 패키지
        self.cv2 = cv2
        self._hog = self._make_hog()
        self._face = self._make_face(face, model_path) if mode != "hog" else None
        if mode != "hog" and self._face is None:
            self.notes.append("얼굴 검출기를 쓸 수 없어 HOG만 사용")

    # ── 검출기 준비 ─────────────────────────────────────────
    def _make_hog(self):
        cv2 = self.cv2
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

        def detect(gray) -> int:
            boxes, _ = hog.detectMultiScale(gray, hitThreshold=0.4, winStride=(8, 8), scale=1.1)
            return len(boxes)
        return detect

    def _make_face(self, face: str, model_path: str):
        if face in ("auto", "yunet"):
            det = self._make_yunet(model_path)
            if det:
                return det
        if face in ("auto", "haar", "yunet"):           # yunet 실패 시에도 Haar로 복구
            det = self._make_haar()
            if det:
                return det
        return None

    def _model_path(self, model_path: str) -> Path:
        if model_path:
            p = Path(model_path)
            return p if p.is_absolute() else REPO / p
        ver = cv_version(self.cv2)
        for need, rel in YUNET_MODELS:
            if ver >= need:
                return REPO / rel
        return REPO / YUNET_MODELS[-1][1]

    def _make_yunet(self, model_path: str):
        cv2 = self.cv2
        ver = cv_version(cv2)
        if ver < YUNET_MIN or not (hasattr(cv2, "FaceDetectorYN_create") or hasattr(cv2, "FaceDetectorYN")):
            self.notes.append(f"YuNet 사용 불가: OpenCV {cv2.__version__} (4.5.4 이상 필요)")
            return None
        path = self._model_path(model_path)
        if not path or not path.exists():
            self.notes.append(f"YuNet 모델 없음: {path}")
            return None
        try:
            create = getattr(cv2, "FaceDetectorYN_create", None) or cv2.FaceDetectorYN.create
            import numpy as np
            options = ((ANALYZE_W, ANALYZE_H), YUNET_SCORE, 0.3, 50)
            if os.name == "nt" and not str(path).isascii() and ver >= (4, 8):
                # Windows OpenCV의 파일 경로 인코딩 문제를 피한다.
                model = np.fromfile(path, dtype=np.uint8)
                yn = create("onnx", model, np.empty(0, dtype=np.uint8), *options)
            else:
                yn = create(str(path), "", *options)
            # 로드 확인: 빈 화면 한 장으로 추론 경로까지 시험한다(모델·버전 불일치는 여기서 드러난다)
            yn.detect(np.zeros((ANALYZE_H, ANALYZE_W, 3), np.uint8))
        except Exception as exc:
            self.notes.append(f"YuNet 로드 실패: {type(exc).__name__}: {exc}"[:200])
            return None
        size = [None]

        def detect(bgr, gray) -> int:
            h, w = bgr.shape[:2]
            if size[0] != (w, h):
                yn.setInputSize((w, h)); size[0] = (w, h)
            _, faces = yn.detect(bgr)
            return 0 if faces is None else len(faces)
        self.face_kind = "yunet"
        self.model = str(path)
        return detect

    def _make_haar(self):
        cv2 = self.cv2
        dirs = []
        if hasattr(cv2, "data") and getattr(cv2.data, "haarcascades", None):
            dirs.append(cv2.data.haarcascades)
        dirs += list(HAAR_DIRS)
        for d in dirs:
            p = Path(d) / HAAR_FILE
            if p.exists():
                cc = cv2.CascadeClassifier(str(p))
                if cc.empty():
                    continue

                def detect(bgr, gray, cc=cc) -> int:
                    eq = cv2.equalizeHist(gray)
                    faces = cc.detectMultiScale(eq, scaleFactor=1.1, minNeighbors=5, minSize=(20, 20))
                    return len(faces)
                self.face_kind = "haar"
                self.model = str(p)
                return detect
        self.notes.append("Haar 얼굴 모델(haarcascade_frontalface_default.xml) 없음")
        return None

    def reset(self) -> None:
        """판정 상태(조도·연속 프레임·유지 시간)를 처음으로 돌린다. 비교 시험에서 시도마다 부른다."""
        self._light, self._hog_run, self._last_hit = None, 0, None

    @property
    def status(self) -> str:
        if self.mode == "hog" or self.face_kind == "none":
            name = "hog"
        else:
            name = self.face_kind + ("+hog" if self.mode == "face+hog" else "")
        return name + (f" ({'; '.join(self.notes)})" if self.notes else "")

    # ── 프레임 준비 ─────────────────────────────────────────
    def prepare(self, jpeg: bytes):
        """JPEG → (bgr 320×240 또는 None, gray 320×240). hog 모드는 0524fae와 같은 경로(회색 디코드 → INTER_AREA)."""
        cv2 = self.cv2
        import numpy as np
        buf = np.frombuffer(jpeg, np.uint8)
        if self.mode == "hog" or self._face is None:
            gray = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
            if gray is None:
                return None, None
            return None, cv2.resize(gray, (ANALYZE_W, ANALYZE_H), interpolation=cv2.INTER_AREA)
        bgr = cv2.imdecode(buf, cv2.IMREAD_REDUCED_COLOR_2)       # 640×480 → 320×240를 디코드 단계에서
        if bgr is None:
            return None, None
        if bgr.shape[1] != ANALYZE_W or bgr.shape[0] != ANALYZE_H:
            bgr = cv2.resize(bgr, (ANALYZE_W, ANALYZE_H), interpolation=cv2.INTER_AREA)
        return bgr, cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # ── 판정 ────────────────────────────────────────────────
    def light_of(self, brightness: float) -> bool:
        if self._light is None or brightness <= LIGHT_OFF_MAX or brightness >= LIGHT_ON_MIN:
            self._light = brightness >= LIGHT_THRESHOLD
        return self._light

    def raw(self, bgr, gray) -> tuple[Optional[str], float]:
        """이번 프레임의 검출 근거: 'face' | 'hog' | None, 검출에 걸린 시간(s)."""
        t0 = time.perf_counter()
        hit = None
        if self._face is not None and self.mode in ("face", "face+hog"):
            if self._face(bgr, gray) > 0:
                hit = "face"
        if hit is None and (self.mode == "hog" or self.mode == "face+hog" or self._face is None):
            if self._hog(gray) > 0:
                hit = "hog"
        return hit, time.perf_counter() - t0

    def decide(self, light: bool, hit: Optional[str], now: float) -> Optional[bool]:
        """연속 프레임 판정과 해제 지연. 얼굴은 1프레임, HOG 단독은 hog_frames 연속, 마지막 검출 뒤 hold_s 동안 유지."""
        if not light:
            self._hog_run = 0
            self._last_hit = None
            return None
        if hit == "hog":
            self._hog_run += 1
        else:
            self._hog_run = 0
        if hit == "face" or (hit == "hog" and self._hog_run >= self.hog_frames):
            self._last_hit = now
            return True
        if self._last_hit is not None and now - self._last_hit <= self.hold_s:
            return True
        return False

    def analyze(self, jpeg: bytes, now: Optional[float] = None) -> Optional[dict]:
        bgr, gray = self.prepare(jpeg)
        if gray is None:
            return None
        import numpy as np
        brightness = round(float(np.median(gray)), 1)
        light = self.light_of(brightness)
        hit, dt = self.raw(bgr, gray) if light else (None, 0.0)
        person = self.decide(light, hit, time.monotonic() if now is None else now)
        return {"light": light, "person": person, "brightness": brightness, "hit": hit, "detect_s": dt}
