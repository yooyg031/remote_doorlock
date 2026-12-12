# 카메라 방문객 판정 모델 (VISION-01)

| 파일 | 용도 | OpenCV | 크기 | SHA-256 |
|---|---|---|---|---|
| `face_detection_yunet_2022mar.onnx` | YuNet 얼굴 검출 | 4.5.4 ~ 4.7 (Raspberry Pi OS Bookworm의 apt 4.6) | 345,478 B | `50ef07f702a31741ca46a4c0d947773b64143b9362780237bf0d427d6c79bab7` |
| `face_detection_yunet_2023mar.onnx` | YuNet 얼굴 검출 | 4.8 이상, 5.x | 232,589 B | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |

- 출처: [opencv/opencv_zoo](https://github.com/opencv/opencv_zoo) `models/face_detection_yunet` — 2023mar은 `main`(48b10fa), 2022mar은 v2 교체 직전 커밋 `7e062e5`. 해시는 저장소 Git LFS 포인터의 oid와 같다.
- 라이선스: MIT (`LICENSE.yunet`, Copyright (c) 2020 Shiqi Yu).
- `server/vision.py`가 설치된 OpenCV 버전을 보고 자동으로 고른다. `RDL_VISION_MODEL`로 바꿀 수 있다.
- 버전과 맞지 않는 모델은 로드 또는 첫 추론에서 실패한다(4.6 + 2023mar: eltwise shape 오류, 5.0 + 2022mar: 출력 개수 오류). 이때 서버는 Haar, 그것도 없으면 기존 HOG로 계속 판정하고 `/api/health`의 `camera.detector`에 사유를 남긴다.
- 얼굴 위치만 쓰며, 얼굴 특징 벡터 추출·등록·식별 모델은 두지 않는다.
- Haar cascade(`haarcascade_frontalface_default.xml`)는 OpenCV 배포본의 파일을 쓴다: pip OpenCV는 `cv2.data.haarcascades`, apt는 `/usr/share/opencv4/haarcascades`(없으면 `sudo apt install -y opencv-data`).
