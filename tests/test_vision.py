"""VISION-01 카메라 판정 시험: 3상태(person true/false/null), 연속 프레임·해제 지연, 2 s 건너뛰기, 4 s 만료, 로드 실패 폴백."""
import time

import pytest

from server.camera import Camera
from server.vision import VisionAnalyzer


def fake(face_hits=None, hog_hits=None):
    """프레임 순서대로 검출 개수를 돌려주는 가짜 검출기."""
    face_hits, hog_hits = list(face_hits or []), list(hog_hits or [])
    det = {"hog": lambda gray: hog_hits.pop(0) if hog_hits else 0}
    if face_hits is not None:
        det["face"] = lambda bgr, gray: face_hits.pop(0) if face_hits else 0
    return det


def run(an: VisionAnalyzer, hits, light=True, t0=100.0, dt=0.75):
    out = []
    for i, hit in enumerate(hits):
        out.append(an.decide(light, hit, t0 + i * dt))
    return out


# ── 판정 규칙 ───────────────────────────────────────────────
def test_hog_mode_keeps_previous_behaviour():
    an = VisionAnalyzer("hog", detectors=fake())
    assert (an.hog_frames, an.hold_s) == (1, 0.0)
    assert run(an, ["hog", None, "hog", None]) == [True, False, True, False]


def test_face_hit_is_immediate_and_held_then_released():
    an = VisionAnalyzer("face+hog", detectors=fake([], []))
    assert (an.hog_frames, an.hold_s) == (2, 1.5)
    # 얼굴 1프레임 → 즉시 있음, 이후 1.5 s(2프레임) 유지, 그 다음 없음
    assert run(an, ["face", None, None, None]) == [True, True, True, False]


def test_hog_only_needs_consecutive_frames():
    an = VisionAnalyzer("face+hog", hog_frames=2, hold_s=0, detectors=fake([], []))
    assert run(an, ["hog", None, "hog", "hog", None]) == [False, False, False, True, False]


def test_low_light_is_unknown_and_resets_state():
    an = VisionAnalyzer("face+hog", detectors=fake([], []))
    assert an.decide(True, "face", 0.0) is True
    assert an.decide(False, None, 0.5) is None          # 저조도는 판단 불가
    assert an.decide(True, None, 0.75) is False         # 유지 시간 안이어도 저조도 뒤에는 이어 붙이지 않는다


def test_raw_order_face_first_then_hog_fallback():
    an = VisionAnalyzer("face+hog", detectors=fake(face_hits=[1, 0, 0], hog_hits=[1, 0]))
    assert an.raw(None, None)[0] == "face"              # 얼굴이 있으면 HOG는 돌리지 않는다
    assert an.raw(None, None)[0] == "hog"
    assert an.raw(None, None)[0] is None
    face_only = VisionAnalyzer("face", detectors=fake(face_hits=[0], hog_hits=[1]))
    assert face_only.raw(None, None)[0] is None         # face 모드는 HOG를 쓰지 않는다


def test_light_hysteresis_unchanged():
    an = VisionAnalyzer("hog", detectors=fake())
    assert an.light_of(55) is True
    assert an.light_of(50) is True      # 45 < b < 60 구간은 이전 값 유지
    assert an.light_of(45) is False
    assert an.light_of(58) is False
    assert an.light_of(60) is True


def test_bad_config_is_rejected():
    with pytest.raises(ValueError):
        VisionAnalyzer("yolo", detectors=fake())
    with pytest.raises(ValueError):
        VisionAnalyzer("face", face="dlib", detectors=fake())


# ── 카메라 루프: 2 s 입력 건너뛰기, 4 s 만료 ────────────────────
class _StubAnalyzer:
    def __init__(self):
        self.calls = 0

    def analyze(self, frame):
        self.calls += 1
        return {"light": True, "person": True, "brightness": 80.0, "hit": "face", "detect_s": 0.01}


def test_stale_and_repeated_frames_are_skipped():
    cam = Camera("none")
    an = _StubAnalyzer()
    assert cam.analyze_once(an) is False                    # 프레임 없음
    cam._out.frame, cam._out.frame_at = b"jpg", time.monotonic() - 2.5
    assert cam.analyze_once(an) is False and an.calls == 0  # 2 s 넘은 프레임
    cam._out.frame_at = time.monotonic()
    assert cam.analyze_once(an) is True and an.calls == 1
    assert cam.analyze_once(an) is False and an.calls == 1  # 같은 프레임은 다시 보지 않는다
    v = cam.vision
    assert v["person"] is True and v["source"] == "face" and v["lag_ms"] >= 0


def test_result_expires_after_4s():
    cam = Camera("none")
    cam._vision = {"light": True, "person": True, "brightness": 80.0, "ts": time.time() - 4.5, "error": None,
                   "source": "face"}
    v = cam.vision
    assert v["person"] is None and v["light"] is None and v["source"] is None
    assert v["error"] == "최근 분석 프레임 없음"
    cam._vision["ts"] = time.time() - 3.0
    assert cam.vision["person"] is True


# ── 실제 OpenCV: 모델 로드와 폴백 ──────────────────────────────
try:
    import cv2
except ImportError:          # OpenCV가 없는 개발 PC에서는 아래 시험만 건너뛴다
    cv2 = None
needs_cv = pytest.mark.skipif(cv2 is None, reason="OpenCV 없음")


@needs_cv
def test_yunet_loads_from_repo_model():
    an = VisionAnalyzer("face+hog", face="yunet")
    assert an.face_kind == "yunet", an.status          # 설치된 OpenCV 버전에 맞는 모델을 고른다
    want = "2023mar" if tuple(int(x) for x in cv2.__version__.split(".")[:2]) >= (4, 8) else "2022mar"
    assert want in an.model
    import numpy as np
    bgr = np.full((240, 320, 3), 128, np.uint8)
    assert an.raw(bgr, bgr[:, :, 0])[0] is None             # 빈 화면에서 검출 없음


@needs_cv
def test_missing_model_falls_back(tmp_path):
    an = VisionAnalyzer("face+hog", face="yunet", model_path=str(tmp_path / "none.onnx"))
    assert an.face_kind in ("haar", "none")
    assert "YuNet 모델 없음" in an.status


@needs_cv
def test_too_old_opencv_falls_back(monkeypatch):
    monkeypatch.setattr(cv2, "__version__", "4.4.0")
    an = VisionAnalyzer("face+hog", face="auto")
    assert an.face_kind in ("haar", "none")
    assert "4.5.4 이상 필요" in an.status


@needs_cv
def test_wrong_model_for_version_falls_back():
    """버전에 맞지 않는 모델을 지정하면 빈 화면 시험 추론에서 실패를 잡아 Haar/HOG로 내려간다."""
    old = tuple(int(x) for x in cv2.__version__.split(".")[:2]) < (4, 8)
    wrong = "models/face_detection_yunet_2023mar.onnx" if old else "models/face_detection_yunet_2022mar.onnx"
    an = VisionAnalyzer("face+hog", face="yunet", model_path=wrong)
    assert an.face_kind in ("haar", "none")
    assert "YuNet 로드 실패" in an.status


@needs_cv
def test_no_face_detector_means_hog_only(monkeypatch, tmp_path):
    import server.vision as vision
    monkeypatch.setattr(vision, "HAAR_DIRS", ())
    monkeypatch.setattr(cv2, "data", None, raising=False)
    an = VisionAnalyzer("face+hog", face="yunet", model_path=str(tmp_path / "none.onnx"))
    assert an.face_kind == "none" and an.status.startswith("hog (")
    import numpy as np
    gray = np.full((240, 320), 128, np.uint8)
    assert an.raw(None, gray)[0] is None                     # HOG만으로 계속 판정


@needs_cv
def test_jpeg_prepare_paths():
    import numpy as np
    ok, jpg = cv2.imencode(".jpg", np.full((480, 640, 3), 90, np.uint8))
    assert ok
    for mode in ("hog", "face+hog"):
        an = VisionAnalyzer(mode, face="haar") if mode != "hog" else VisionAnalyzer("hog")
        r = an.analyze(jpg.tobytes(), now=1.0)
        assert r["light"] is True and r["person"] is False and r["brightness"] == pytest.approx(90, abs=2)
    dark = cv2.imencode(".jpg", np.full((480, 640, 3), 20, np.uint8))[1].tobytes()
    assert VisionAnalyzer("hog").analyze(dark)["person"] is None
