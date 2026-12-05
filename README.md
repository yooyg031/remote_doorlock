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
# 브라우저: http://127.0.0.1:8000  → 로그인 없이 바로 트윈 화면 (DCR-002)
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

웹 로그인 없이 실행하면 Pi는 루프백 주소에서만 시작하고, HTTP와 WebSocket의 실제 연결 상대도 루프백이어야 한다. Pi를 Serve 전용으로 운영한다면 `.env`에 `RDL_TAILSCALE_IDENTITY_REQUIRED=true`를 설정해 Tailscale Serve의 사용자 식별 헤더가 없는 요청을 차단할 수 있다. 로컬 `/healthz`는 상태 점검용으로 유지된다. 원격 제어 권한은 tailnet의 Grants 또는 ACL로 제한하고 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)를 사용한다. 공개 Funnel이나 범용 로컬 프록시에 연결하면 루프백 확인만으로 해당 경로의 사용자 권한을 판단할 수 없다.

## 3. 아두이노 업로드
- Arduino IDE 2.x에서 `firmware/rdl_door/rdl_door.ino` 열기 → 라이브러리 관리자에서 **Keypad** (Mark Stanley, Alexander Brevig) 설치 → 보드 *Arduino Uno* → 업로드.
- 업로드 전 `config.h`의 `RDL_DEFAULT_PIN`을 바꾸고, 리드 스위치 극성 `REED_CLOSED_LEVEL`을 실물로 확인한다.
- 빌드 결과 (avr-gcc 7.3 확인): 프로그램 13.7 KB (41.7 %), RAM 1,242 B (60.6 %).

## 4. 시험
```bash
make -C firmware test          # 펌웨어 코어 30항목
python -m pytest -q tests      # 프레임 규약 + 시뮬레이터↔서버↔WebSocket 통합
```
통합 시험 내용: 로그인·시도 제한, 원격 열기(서보 중간 각도 전달), 리드 스위치 이벤트, 문짝 열림 시 잠금 거부, 문 미개방 7초 재잠금·문 닫힘 후 2초 자동 잠금, 개발자 인터록, 현장 키패드, 무응답 시 재전송·실패 처리, 기록 API·CSV.

## 5. 주간 개발보고서
```bash
python tools/weekly_report.py --week 1      # → reports/RDL_주간개발보고서_1주차.docx
```
커밋 메시지는 `[RDL-LOC-001] 키패드 PIN 비교 구현` 형식. 일정 실적·시험·이슈는 `docs/progress.json`에 적는다.

## 6. 점검 체크리스트
| # | 항목 | 처리 |
|---|---|---|
| 1 | 로그인 후 권한 공백 | 웹 로그인 없음(DCR-002) — 서버는 127.0.0.1에만 열고 tailscale serve로 tailnet 기기만 접속. 개발자 명령은 인터록 필요. `RDL_LOGIN_REQUIRED=true`면 모든 페이지·API·`/ws`·`/stream.mjpg`가 세션 확인 |
| 2 | 입력·DB·API 실패 흐름 | 시리얼 무응답 → 1회 재전송 후 실패 응답. 프레임 오류는 버리고 집계. DB·알림 실패는 기록만 하고 제어는 계속 |
| 3 | 중복 클릭·요청 | 버튼 비활성, 서버 "처리 중" 거절, 요청 id 중복 무시, 펌웨어는 같은 번호 재실행 안 함 |
| 4 | DB 부분 저장 | 이벤트 1건 = 트랜잭션 1건, 기록 큐가 밀려도 제어 경로 영향 없음 |
| 5 | 키·토큰·개인정보 노출 | `.env`(600, Git 제외), 로그에 토큰 미기록, PIN은 아두이노 밖으로 안 나감(자릿수만) |
| 6 | 라이브러리 버전 | `requirements.txt`에 시험한 버전 고정, Keypad 라이브러리 이름 명시 |
| 7 | 롤백 | 동작 확인한 커밋에 태그 → `git checkout <태그> && sudo systemctl restart rdl`. 펌웨어는 이전 버전 재업로드 |
| 8 | 로깅·헬스체크 | `/healthz`(무인증 최소), `/api/health`(상세), 트윈 화면의 오류·재전송·무응답 카운터, `journalctl -u rdl` |

## 일반 동작과 벤치 모의 시험

일반 동작에서는 올바른 PIN 또는 인증된 원격 열기 요청으로 서보에 90°를 지령한다. 문을 열지 않으면 7초 후, 열었다 닫으면 리드 스위치가 닫힘을 감지한 뒤 2초 후 잠근다. 닫힌 문에 새 해제 요청이 들어오면 7초 대기를 새로 시작하고, 같은 요청의 재전송은 시간을 연장하지 않는다. 문이 열린 동안 자동·수동 잠금을 차단한다. 잠금 이동 중 문이 열리면 서보를 해제 위치로 되돌린다. 문을 연 채 부팅하면 해제 위치에서 시작한다.

리드 스위치는 문짝의 개폐만 감지한다. 트윈의 서보 각도와 잠금 위치는 지령이며 빗장 위치 피드백은 별도 센서가 필요하다. 초음파는 접근 표시용이다.

일반 Uno 스케치의 로컬 PIN은 길이 4~8자리인 `RDL_DEVICE_PIN`을 개인 빌드 환경에서 명시적으로 설정해야 활성화된다. 이 값은 저장소와 공유 빌드 로그에서 제외한다. 설정하지 않은 일반 빌드는 키패드 PIN으로 해제할 수 없다. 시험용 PIN은 `RDL_BENCH_SERVO=1` 벤치 시험에서 사용한다.

### 일반 RFID 카드로 개방

Pi의 RC522 SPI0를 사용한다. 카드 등록은 서버의 `.env`에서 관리하며 일반 Uno 펌웨어의 기존 `UNLOCK`과 자동 재잠금을 사용한다. `RDL_HARDWARE_TEST=false`에서도 사용할 수 있다.

1. Pi의 SPI를 활성화하고 `python3-spidev`와 `python3-rpi.gpio`를 설치한다. 기존 설치의 가상환경은 시스템 패키지에 접근할 수 있어야 한다.
2. Pi에서 `sudo systemctl stop rdl`로 리더를 비운 뒤 프로젝트 폴더에서 `.venv/bin/python -m server.rfid_test`를 실행한다. 카드 한 장을 대면 얻은 UID를 `.env`의 `RDL_RFID_ALLOWED_UIDS`에 입력하고 `sudo systemctl start rdl`로 서비스를 시작한다. 복수 카드는 쉼표로 구분한다. 카드를 폐기하려면 해당 UID를 제거하고 서비스를 재시작한다.
3. 등록 카드로 한 번 개방되고 카드를 계속 대고 있어도 재구동하지 않는지 확인한다. 미등록 카드와 Uno 미연결 상태의 동작도 확인한다. 등록 목록이 비어 있으면 일반 RFID 개방은 비활성이다.

이 방식은 카드 UID 목록 비교를 사용하는 시제품용 접근 제어다. 실사용 출입 통제에는 카드 자체를 암호학적으로 인증하는 구성이 필요하다. 카드 UID는 저장소·웹 응답·운용 이벤트 로그에서 제외한다.

로그인 후 `/api/health`의 `rfid`에서 일반 RFID의 활성 여부, 리더 상태와 마지막 처리 결과를 확인할 수 있다. UID 판독에 실패하면 카드를 대고 있는 동안 최대 세 번 판독하며, Uno가 끊겼거나 다른 명령을 처리 중이면 현재 접촉의 개방 요청을 대기열에 남기지 않는다.

### Pi와 Uno 구동 명령 호환성

Pi는 `LOCK`, `UNLOCK`, `SERVO`, `SIM` 전에 `LEASE`를 요청한다. Uno가 발급한 허가는 1.5초 동안 한 번 사용할 수 있다. 연결 복구 뒤에도 수신 버퍼에 남을 수 있는 만료 프레임은 Uno가 거절한다. 두 장치를 같은 소스 기준으로 업데이트한다. 구형 Uno가 `LEASE`를 지원하지 않으면 Pi는 구동 명령을 보내지 않는다.

단독 키패드 결선 진단은 `firmware/diagnostics/rdl_keypad_test/rdl_keypad_test.ino`에서 실행한다. 전용 벤치에서 단독 스케치를 올리고 115200 baud 시리얼 모니터의 16개 키 입력 안내를 따른다. 시험이 끝나면 프로젝트 펌웨어를 다시 업로드한다.
