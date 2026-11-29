# RDL — 원격 디지털 도어락 (디지털 트윈 원격 디버깅)

라즈베리파이 3B+ · 아두이노 UNO로 만든 원격 디지털 도어락. 실물 동작을 웹 **디지털 트윈**에 그대로 재현하고,
Tailscale로 외부망에서도 트윈을 보며 직접 제어·디버깅할 수 있다.

```
[브라우저] ──WebSocket (Tailscale)──▶ [라즈베리파이: FastAPI] ──USB 시리얼 115200──▶ [아두이노 UNO]
                                        카메라 · SQLite · Telegram                 키패드 · 초음파 · 리드 스위치 · 서보 · LED · 부저
```

설계 기준: [`docs/RDL_코드설계서.md`](docs/RDL_코드설계서.md) · 작업 규칙: [`CLAUDE.md`](CLAUDE.md) · 실물 배선: [`docs/RDL_시스템ICD.md`](docs/RDL_시스템ICD.md) · 규격서 대비 변경: [`docs/설계변경이력.md`](docs/설계변경이력.md) (DCR-001 웹 서버 Flask → FastAPI)

## 1. 실물 없이 PC에서 돌려 보기 (SIL 시뮬레이터)
펌웨어 판단 로직(`core.cpp`)을 PC에서 그대로 실행하고, 가상 시리얼로 서버와 연결한다.
```bash
pip install -r requirements.txt
make -C firmware sim
./firmware/build/rdl_sim --link /tmp/rdl-uno --auto      # 터미널 1 — 명령: visitor ok / visitor bad / door open / key 1234#
python -m server.passwd                                    # 출력값을 .env에 (아래 2-3)
RDL_SERIAL_PORT=/tmp/rdl-uno RDL_COOKIE_SECURE=false RDL_CAMERA=none python -m server   # 터미널 2
# 브라우저: http://127.0.0.1:8000
```

## 2. 라즈베리파이 설치
1. 패키지
   ```bash
   sudo apt install -y python3-venv python3-picamera2 git
   git clone <저장소> ~/rdl && cd ~/rdl
   python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements.txt
   ```
2. 시리얼 장치 이름 고정 (선택): `sudo cp deploy/99-rdl-uno.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`
3. 설정: `cp .env.example .env && chmod 600 .env` → `.venv/bin/python -m server.passwd` 출력값을 `.env`에 넣는다.
4. 자동 실행: `sudo cp deploy/rdl.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now rdl`
5. 외부 접속 (Tailscale): 서버는 `127.0.0.1:8000`에만 열려 있다. tailnet 안에 HTTPS로 내보낸다.
   ```bash
   sudo tailscale serve --bg 8000        # 명령 형식은 버전마다 다름 — `tailscale serve --help`로 확인 (확실하지 않음)
   tailscale serve status                # https://<기기이름>.<tailnet>.ts.net
   ```
   스마트폰에 Tailscale 앱을 설치하고 같은 계정으로 로그인한 뒤 위 주소로 접속한다. `tailscale ping <라즈베리파이>`로 direct 연결 여부를 확인한다.

## 3. 아두이노 업로드
- Arduino IDE 2.x에서 `firmware/rdl_door/rdl_door.ino` 열기 → 라이브러리 관리자에서 **Keypad** (Mark Stanley, Alexander Brevig) 설치 → 보드 *Arduino Uno* → 업로드.
- 업로드 전 `config.h`의 `RDL_DEFAULT_PIN`을 바꾸고, 리드 스위치 극성 `REED_CLOSED_LEVEL`을 실물로 확인한다.
- 빌드 결과 (avr-gcc 7.3 확인): 프로그램 13.7 KB (41.7 %), RAM 1,242 B (60.6 %).

## 4. 시험
```bash
make -C firmware test          # 펌웨어 코어 30항목
python -m pytest -q tests      # 프레임 규약 + 시뮬레이터↔서버↔WebSocket 통합
```
통합 시험 내용: 로그인·시도 제한, 원격 열기(서보 중간 각도 전달), 리드 스위치 이벤트, 문짝 열림 시 잠금 거부, 10 s 자동 재잠금, 개발자 인터록, 현장 키패드, 무응답 시 재전송·실패 처리, 기록 API·CSV.

## 5. 주간 개발보고서
```bash
python tools/weekly_report.py --week 1      # → reports/RDL_주간개발보고서_1주차.docx
```
커밋 메시지는 `[RDL-LOC-001] 키패드 PIN 비교 구현` 형식. 일정 실적·시험·이슈는 `docs/progress.json`에 적는다.

## 6. 점검 체크리스트
| # | 항목 | 처리 |
|---|---|---|
| 1 | 로그인 후 권한 공백 | 모든 페이지·API·`/ws`·`/stream.mjpg`가 세션 확인. 개발자 명령은 로그인 + 인터록 |
| 2 | 입력·DB·API 실패 흐름 | 시리얼 무응답 → 1회 재전송 후 실패 응답. 프레임 오류는 버리고 집계. DB·알림 실패는 기록만 하고 제어는 계속 |
| 3 | 중복 클릭·요청 | 버튼 비활성, 서버 "처리 중" 거절, 요청 id 중복 무시, 펌웨어는 같은 번호 재실행 안 함 |
| 4 | DB 부분 저장 | 이벤트 1건 = 트랜잭션 1건, 기록 큐가 밀려도 제어 경로 영향 없음 |
| 5 | 키·토큰·개인정보 노출 | `.env`(600, Git 제외), 로그에 토큰 미기록, PIN은 아두이노 밖으로 안 나감(자릿수만) |
| 6 | 라이브러리 버전 | `requirements.txt`에 시험한 버전 고정, Keypad 라이브러리 이름 명시 |
| 7 | 롤백 | 동작 확인한 커밋에 태그 → `git checkout <태그> && sudo systemctl restart rdl`. 펌웨어는 이전 버전 재업로드 |
| 8 | 로깅·헬스체크 | `/healthz`(무인증 최소), `/api/health`(상세), 트윈 화면의 오류·재전송·무응답 카운터, `journalctl -u rdl` |
