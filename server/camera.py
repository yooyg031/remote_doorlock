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
    def __init__(self, mode: str = "auto", size: tuple[int, int] = (640, 480)):
        self.mode, self.size = mode, size
        self.available = False
        self.error = ""
        self._out = _Output()
        self._cam = None
        self._vision_stop = threading.Event()
        self._vision_worker: threading.Thread | None = None
        self._vision = {"light": None, "person": None, "brightness": None, "ts": None, "error": None}

    @property
    def vision(self) -> dict:
        result = self._vision
        if result["ts"] is not None and time.time() - result["ts"] > 4:
            return dict(result, light=None, person=None, brightness=None, error="최근 분석 프레임 없음")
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

    def _analyze(self) -> None:
        try:
            import cv2
            import numpy as np

            detector = cv2.HOGDescriptor()
            detector.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            last_frame = 0.0
            light = None
            while not self._vision_stop.wait(0.75):
                with self._out.cond:
                    frame, frame_at = self._out.frame, self._out.frame_at
                if frame is None or frame_at == last_frame or time.monotonic() - frame_at > 2:
                    continue
                last_frame = frame_at
                gray = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_GRAYSCALE)
                if gray is None:
                    continue
                sample = cv2.resize(gray, (320, 240), interpolation=cv2.INTER_AREA)
                brightness = round(float(np.median(sample)), 1)
                if light is None or brightness <= 45 or brightness >= 60:
                    light = brightness >= 53
                person = None
                if light:
                    boxes, _ = detector.detectMultiScale(sample, hitThreshold=0.4, winStride=(8, 8), scale=1.1)
                    person = len(boxes) > 0
                self._vision = {"light": light, "person": person, "brightness": brightness,
                                "ts": time.time(), "error": None}
        except ImportError:
            self._vision = dict(self._vision, error="OpenCV를 설치하면 카메라 감지를 사용할 수 있습니다.")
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
