# 웹 화면과 제어 서버 연동

[로그인](../../server/static/login.html) → [제어 화면](../../server/static/twin.html) · [스타일](../../server/static/twin.css) · [상태 처리](../../server/static/twin.js)

| 화면에서 하는 일 | 통신과 처리 | 확인 근거 |
|---|---|---|
| 로그인과 영상 재생 | HTTPS 로그인 후 MJPEG `/stream.mjpg`를 재생한다. | TC-01·02 |
| 열기·잠금 | `/ws`의 cmd 요청을 [FastAPI](../../server/app.py)가 받아 [시리얼 브리지](../../server/bridge.py)에서 구동 허가와 명령을 교환한다. | TC-03 |
| 도어 모형 | res는 명령 결과, tlm은 문 상태·서보 지령, link는 연결 상태를 전달한다. 서보 지령은 실제 체결을 보증하지 않는다. | TC-04·05 |
| 접근·영상 | tlm.dist는 거리, `/api/health`의 camera.vision은 사람 검출 결과다. 어두우면 영상 판정을 보류한다. | TC-09·V-01 |
| 최근 기록과 알림 | `/api/logs`와 CSV로 이력을 대조하고 notifier의 성공·실패 수와 스마트폰 수신을 구분한다. | TC-06 |
| RFID | rfid.last_result의 commanded와 offline은 각각 지령 전달과 Uno 미연결을 뜻한다. | TC-11 |

**화면 보완 사항**　그림 10에 남은 100cm 이탈 안내선은 구버전이다. [현재 펌웨어](../../firmware/rdl_door/config.h)는 50cm 이하 1초 접근, 초과 2초 이탈을 사용한다. [인계 및 검증 기준](../../DIRECTION_NOTE.md) · [2주차 실측 결과](../week2/README.md)
