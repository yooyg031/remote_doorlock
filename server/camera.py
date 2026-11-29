"""카메라 MJPEG 스트림 — picamera2 공식 MJPEG 서버 예제 구조를 따른다.
트윈 데이터(WebSocket)와 분리된 별도 HTTP 스트림으로 보내 서로의 지연에 영향을 주지 않는다."""
from __future__ import annotations

import io
import logging
import threading

log = logging.getLogger("rdl.camera")


class _Output(io.BufferedIOBase):
    def __init__(self) -> None:
        self.frame: bytes | None = None
        self.cond = threading.Condition()

    def write(self, buf) -> int:
        with self.cond:
            self.frame = bytes(buf)
            self.cond.notify_all()
        return len(buf)


class Camera:
    def __init__(self, mode: str = "auto", size: tuple[int, int] = (640, 480)):
        self.mode, self.size = mode, size
        self.available = False
        self.error = ""
        self._out = _Output()
        self._cam = None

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
            log.info("카메라 시작 %sx%s", *self.size)
        except Exception as e:  # 카메라가 없거나 picamera2 미설치
            self.error = f"{type(e).__name__}: {e}"
            log.warning("카메라 사용 불가 — %s", self.error)

    def stop(self) -> None:
        if self._cam:
            try:
                self._cam.stop_recording()
            except Exception:
                pass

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
