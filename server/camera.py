"""카메라 MJPEG 스트림 — picamera2 공식 MJPEG 서버 예제 구조를 따른다.
트윈 데이터(WebSocket)와 분리된 별도 HTTP 스트림으로 보내 서로의 지연에 영향을 주지 않는다."""
from __future__ import annotations

import io
import logging
import threading
import time

log = logging.getLogger("rdl.camera")


class _Output(io.BufferedIOBase):
    def __init__(self) -> None:
        self.frame: bytes | None = None
        self.frame_at = 0.0
        self.cond = threading.Condition()

    def write(self, buf) -> int:
        with self.cond:
            self.frame = bytes(buf)
            self.frame_at = time.monotonic()
            self.cond.notify_all()
        return len(buf)


class Camera:
    FRAME_MAX_AGE_S = 2.0      # 이보다 오래된 프레임은 분석하지 않는다
    RESULT_MAX_AGE_S = 4.0     # 이보다 오래된 판정은 null로 내보낸다
    PERIOD_S = 0.75            # 분석 주기

    def __init__(self, mode: str = "auto", size: tuple[int, int] = (640, 480), vision: dict | None = None):
        self.mode, self.size = mode, size
        self.vision_opts = dict(vision or {})      # VisionAnalyzer 인자 (mode, face, model_path, hog_frames, hold_s)
        self.detector = "hog"
        self.available = False
        self.error = ""
        self._out = _Output()
        self._cam = None
        self._vision_stop = threading.Event()
        self._vision_worker: threading.Thread | None = None
        self._vision = {"light": None, "person": None, "brightness": None, "ts": None, "error": None}
        self._last_frame = 0.0

    @property
    def vision(self) -> dict:
        result = self._vision
        if result["ts"] is not None and time.time() - result["ts"] > self.RESULT_MAX_AGE_S:
            return dict(result, light=None, person=None, brightness=None, source=None,
                        error="최근 분석 프레임 없음")
        return result

    def start(self) -> None:
        if self.mode == "none":
            self.error = "카메라 사용 안 함"
            return
        try:
            from picamera2 import Picamera2
            from picamera2.encoders import MJPEGEncoder
            from picamera2.outputs import FileOutput
            cam = Picamera2()
            cam.configure(cam.create_video_configuration(main={"size": self.size}))
            cam.start_recording(MJPEGEncoder(), FileOutput(self._out))
            self._cam = cam
            self.available = True
            self._vision_stop.clear()
            self._vision_worker = threading.Thread(target=self._analyze, name="rdl-camera-vision", daemon=True)
            self._vision_worker.start()
            log.info("카메라 시작 %sx%s", *self.size)
        except Exception as e:  # 카메라가 없거나 picamera2 미설치
            self.error = f"{type(e).__name__}: {e}"
            log.warning("카메라 사용 불가 — %s", self.error)

    def stop(self) -> None:
        self._vision_stop.set()
        if self._vision_worker:
            self._vision_worker.join(timeout=2)
        if self._cam:
            try:
                self._cam.stop_recording()
            except Exception:
                pass

    def make_analyzer(self):
        from .vision import VisionAnalyzer
        analyzer = VisionAnalyzer(**self.vision_opts)
        self.detector = analyzer.status
        log.info("카메라 판정 방식: %s", self.detector)
        return analyzer

    def analyze_once(self, analyzer) -> bool:
        """가장 최근 MJPEG 프레임 하나를 판정한다. 새 프레임이 없거나 오래됐으면 False (기존 판정 유지 → 4 s 뒤 만료)."""
        with self._out.cond:
            frame, frame_at = self._out.frame, self._out.frame_at
        if frame is None or frame_at == self._last_frame or time.monotonic() - frame_at > self.FRAME_MAX_AGE_S:
            return False
        self._last_frame = frame_at
        r = analyzer.analyze(frame)
        if r is None:
            return False
        self._vision = {"light": r["light"], "person": r["person"], "brightness": r["brightness"],
                        "ts": time.time(), "error": None,
                        # 추가 필드(VISION-01): 근거와 지연. 화면은 앞의 5개만 쓴다.
                        "source": r["hit"], "detector": self.detector,
                        "detect_ms": round(r["detect_s"] * 1000, 1),
                        "lag_ms": round((time.monotonic() - frame_at) * 1000, 1)}
        return True

    def _analyze(self) -> None:
        try:
            analyzer = self.make_analyzer()
            while not self._vision_stop.wait(self.PERIOD_S):
                self.analyze_once(analyzer)
        except ImportError:
            self._vision = dict(self._vision, error="OpenCV를 설치하면 카메라 감지를 사용할 수 있습니다.")
        except ValueError as exc:      # RDL_VISION_* 설정 오류
            self.detector = "설정 오류"
            self._vision = dict(self._vision, light=None, person=None, brightness=None, error=str(exc))
            log.warning("카메라 판정 설정 오류 — %s", exc)
        except Exception as exc:
            self._vision = dict(self._vision, light=None, person=None, brightness=None, error="카메라 감지 오류")
            log.warning("카메라 감지 중단 — %s", exc)

    def frames(self):
        """multipart/x-mixed-replace 본문 생성기 (스레드풀에서 실행)"""
        while True:
            with self._out.cond:
                if not self._out.cond.wait(timeout=5.0):
                    return
                frame = self._out.frame
            if frame:
                yield (b"--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(frame)).encode() + b"\r\n\r\n" + frame + b"\r\n")
