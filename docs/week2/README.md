# 2주차 시제품 통합 검증

[실제 웹 화면 포함 Colab 보고서](https://colab.research.google.com/drive/145DUQEHnEneZX4CuP5vTR-k9UyJxkWbe) · [개발규격서](https://colab.research.google.com/drive/1C3OxI8hfqm_w-VmSWYlfRdaHz7tbb0wF) · [시험 계획](HANDOFF.md) · [웹 연동](../web/README.md) · [개발 이력](../RDL_개발이력_및_보고서.md)

2026년 12월 13일 기준으로 [초기 통합본](https://github.com/yooyg031/remote_doorlock/tree/87d61c1)과 [알림·거리 변경](https://github.com/yooyg031/remote_doorlock/tree/e1c7112)을 구분했다. 보고서 10장의 그림 9는 잠금 및 영상 화면, 그림 10은 33cm 접근과 부품 상태 화면이다.

| 시험 | 실측 결과 | 범위와 한계 |
|---|---|---|
| TC-01·02 | PC 영상 640×480, 평균 30.09 FPS | 모바일 일반 탭에서 외부 접속 확인. 최초 세션 종료 원인은 미확정 |
| V-01 | 약 30cm 정면에서 HOG 0/10, YuNet과 HOG 병행 10/10 | 빈 배경 오탐 각 0/10. 동일 참가자 연속 구간 |
| TC-03 | 해제 10회, 잠금 10회 모두 일치 | 평균 상태 확인 437.9ms, 401.5ms |
| TC-04 | USB 분리 직전부터 끊김 화면 확인까지 8.836초 이내 | 포트를 유지한 모의 정지는 23.44초 |
| TC-05 | 미개방 7.022초, 닫힘 후 2.025초에 재잠금 시작 | 잠금 중 재개방에 따른 방향 전환은 육안 확인 |
| TC-06 | CSV 10건 일치, Telegram 5종 수신 | 단말 수신과 서버 카운터 구분 |
| TC-07 | 5회 오류 후 30.086초, 30.077초 차단 | 차단 중 거부와 해제 후 복귀 확인 |
| TC-08 | 9V 망간전지 단독 구동 실패, USB 복구 | 기동 전류와 전압 강하는 미측정 |
| TC-09 | 미입력, 실패, 성공, 실패 후 성공, 미입력 재현 확인 | 50cm 이하 1초 접근, 초과 2초 이탈 |
| TC-10 | 재시작 네 조건에서 닫힘 0°, 열림 90° | STATUS 11~29ms, 체크섬 오류 0건 |
| TC-11 | 태그 입력 5조건 확인 | 등록 UID 인증은 미지원. 첫 두 조건은 서버 이력과 실물로 대조 |
| TC-12 | 주요 부품 7종 대조 | 5분 시연 영상 확인 대기 |

## 코드와 검증 경로

[펌웨어 설정](../../firmware/rdl_door/config.h) · [제어 시험](../../firmware/test/test_core.cpp) · [이벤트 처리](../../server/app.py) · [알림 전송](../../server/notifier.py) · [알림 시험](../../tests/test_notifier.py)

원본 로그와 개인 설정은 저장소에서 제외했다. PC 모의 시험은 [실행 안내](../../README.md)를 따른다.

## 게시 전 회귀 시험

Ubuntu에서 일반 코어 96건, 벤치 코어 134건이 통과했다. 두 빌드에 공통 시험이 포함돼 있다. Python 3.12와 opencv-python-headless 4.10.0.84, NumPy 1.26.4에서 서버·영상·시리얼 모의 시험 46건이 통과했다. OpenCV 버전을 지정하지 않은 별도 환경에서는 HOGDescriptor가 없어 영상 시험 6건이 실패했다. 영상 비교 시 장비와 동일한 OpenCV 4.10 계열을 사용한다.
