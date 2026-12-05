# CLAUDE.md — RDL 원격 디지털 도어락

이 저장소에서 Claude Code가 작업할 때 따르는 규칙. 설계 기준은 `docs/RDL_코드설계서.md`, 실물 배선은 `docs/RDL_시스템ICD.md`(원본 데이터 `tools/breadboard.py`).

공동 개발 작업은 [DIRECTION_NOTE.md](DIRECTION_NOTE.md)의 대기 작업·완료 기준·리뷰를 확인하고 시작한다. 결과와 연동 요청은 같은 문서에 기록한다.

## 구성
- `firmware/` 아두이노 UNO 펌웨어. 판단 로직은 `rdl_door/core.cpp`(Arduino API 비의존), 하드웨어 입출력은 `rdl_door.ino`.
- `server/` 라즈베리파이 FastAPI 서버 (WebSocket 트윈, 시리얼 브리지, SQLite, Telegram, 카메라).
- `tools/weekly_report.py` Git 커밋 → 주간 개발보고서 .docx.

## 변경하면 안 되는 약속
- 시리얼: **115200 bps 8N1**, 프레임 `@body*CS\n`, 최대 80 B, 결과 문자열 **"문 열림" / "문 닫힘"** (개발규격서 RDL-EVT-001).
- 핀: 1.2절 표 (리드 스위치 A5, 서보 D10 …). 바꾸면 설계서·`config.h`·`tools/breadboard.py`·시스템 ICD를 함께 고치고 `tests/test_wiring.py`로 확인한다.
- 펌웨어 `proto.cpp`와 서버 `proto.py`의 체크섬·형식은 항상 같아야 한다 (`tests/test_proto.py`가 확인).
- 문짝이 열려 있으면 빗장을 내밀지 않는다. 시작 상태는 항상 잠금.
- PIN·토큰·비밀번호 원문을 코드·로그·커밋에 넣지 않는다 (`.env`, `config.h`의 기본 PIN은 실사용 전 교체).

## 규격서와 다르게 구현할 때 (설계 변경 이력)
- 개발규격서(RDL_v0.5)와 다른 결정을 하면 `docs/설계변경이력.md`에 DCR 번호로 기록하고, `docs/progress.json`의 `changes`에도 같은 내용을 넣는다. 주간 보고서 9장에 자동으로 들어간다.
- 최종보고서에는 `docs/설계변경이력.md`의 표와 사유를 그대로 옮긴다.
- 현재 기록: **DCR-001** 웹 서버 Flask → FastAPI (디지털 트윈 WebSocket·지연 최소화). 서버는 FastAPI로 계속 개발한다.
- **DCR-002** 웹 로그인 화면 제거 — 주소를 열면 바로 트윈 화면 (`RDL_LOGIN_REQUIRED=false` 기본). 웹 계정을 추가하지 않는다. 접속 제한은 127.0.0.1 바인딩 + tailscale serve, 개발자 명령 인터록은 유지.

## 작업 후 반드시 실행
```bash
make -C firmware test        # 펌웨어 코어 단위시험
python -m pytest -q tests    # 프레임 + 시뮬레이터 연동 시험
```
AVR 빌드 확인은 `make -C firmware avr-check` (ArduinoCore-avr, Servo, Keypad 경로 필요).

## 커밋 규칙 (주간 보고서와 자동 연결)
- 형식: `[요구번호] 작업 내용` — 예) `[RDL-LOC-001] 키패드 PIN 비교 구현`
- 여러 요구: `[RDL-CTL-001·002] …`, 요구번호 없는 작업: `[ETC] …`
- 보고서: `python tools/weekly_report.py --week N` (주차 정보는 `docs/progress.json`에 갱신)
