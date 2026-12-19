# RDL 원격 디지털 도어락

집 밖에서 현관 영상을 확인하고 웹으로 잠금을 제어하는 시제품이다. **원격 열기 10회와 잠금 10회 모두** 웹 표시가 실물 서보 및 LED 동작과 일치했다. 현관문이 열린 동안에는 잠금을 보류하고 닫히면 자동으로 다시 잠근다.

## 요구사항 분석과 프로젝트 목표

개발규격서의 25개 요구사항을 영상 4개, 제어 4개, 기록·알림 3개, 현장 입력 5개, 통신 5개, 시스템 4개로 분류했다. 각 요구사항에 시험 번호를 지정하고, 웹 표시와 장치 응답, 실물 동작을 대조했다.

| 사용 상황 | 설계 목표 | 검증 방법 |
|---|---|---|
| 집 밖에서 방문객을 확인한다 | PC와 스마트폰에서 현관 영상을 보고 원격으로 열고 잠근다 | 영상 수신 속도와 원격 명령별 서보·LED 동작 확인 |
| 잠금을 풀어도 통행하지 않거나 현관문이 계속 열려 있다 | 미개방 시 7초 후, 통행 시 닫힘 감지 2초 후 잠금을 시작한다 | 리드 스위치 상태와 서보 지령을 시간순으로 대조 |
| 현장에서 출입을 시도한다 | 접근과 인증 결과를 기록하고 PIN 연속 오입력을 제한한다 | 키패드·태그 시험 후 웹 기록, CSV, Telegram 수신 내역 대조 |
| USB 연결이나 서버가 중단된다 | 원격 조작을 차단하고 복구 시 현관문 상태에 맞춰 제어를 재개한다 | USB 단절, 재시작, Uno 독립 전원 조건을 분리해 시험 |

## 시스템 설계와 구현

```
[브라우저] ──WebSocket (Tailscale)──▶ [라즈베리파이: FastAPI] ──USB 시리얼 115200──▶ [아두이노 UNO]
                                        카메라 · SQLite · Telegram                 키패드 · 초음파 · 리드 스위치 · 서보 · LED · 부저
```

**1주차에는 원격 제어 경로를 구현했다.** [웹 화면](docs/web/README.md)에서 열기와 잠금을 누르면 [FastAPI 서버](server/app.py)가 로그인과 연결 상태를 확인하고 명령을 보낸다. [Uno 제어 로직](firmware/rdl_door/core.cpp)은 리드 스위치 입력에 따라 서보와 LED를 구동한다. 웹 디지털 트윈은 현관문 개폐 상태와 서보 지령을 구분해 표시한다.

**2주차에는 실물 시험 결과로 설계를 보완했다.** 근거리에서 전신이 화면 밖으로 잘려 [YuNet 얼굴 검출](server/vision.py)을 추가했다. 방문객이 물러난 뒤에도 기록이 계속되는 문제는 [접근·이탈 경계를 50cm로 통일](https://github.com/yooyg031/remote_doorlock/commit/e1c7112)해 개선했다. 50cm 이하가 1초 지속되면 방문을 기록하고, 50cm 초과가 2초 지속되면 종료한다.

[코드 설계서](docs/RDL_코드설계서.md) · [배선 및 통신 규약](docs/RDL_시스템ICD.md) · [설계 변경 이력](docs/설계변경이력.md) · [작업 규칙](CLAUDE.md)

## 설계 검증 결과

| 검증 항목 | 실측 결과 | 시험 |
|---|---|---|
| 영상과 근거리 검출 | PC에서 640×480 영상 평균 30.09fps. 약 30cm 정면에서 HOG 단독 0/10, YuNet 병행 10/10 | TC-01·02, V-01 |
| 원격 제어와 재잠금 | 상태 확인까지 평균 열기 437.9ms, 잠금 401.5ms. 미개방 시 7.022초, 닫힘 후 2.025초에 재잠금 시작 | TC-03·05 |
| 기록과 알림 | CSV 표본 10건 일치. 원격 열기·잠금, 방문객 접근, 키패드 해제, 자동 재잠금 알림 5종 수신 | TC-06·09 |
| 현장 입력 | 오입력 5회 후 약 30초간 입력 차단. RFID 태그를 12초간 유지해도 개방 요청은 1회 | TC-07·11 |
| 연결 복구 | USB 단절 시 조작 차단. Uno와 서버를 각각 재시작한 뒤 닫힘 0°, 열림 90° 유지 | TC-04·10 |
| 독립 전원 | 9V 망간전지 단독 구동 시 LED가 떨리고 서보가 회전하지 않아 현장 개방 실패 | TC-08 |

**2주차 판정** · 25개 중 충족 18개, 개정된 RFID 태그 입력 범위에서 충족 1개, 부분 확인 4개, 미충족 1개, 제출 영상 확인 대기 1개다. [항목별 시험 결과와 확인 범위](docs/week2/README.md)에서 세부 근거를 볼 수 있다.

**향후 개선** · 서보 기동 전압과 전류를 측정해 독립 전원을 보완하고, 태그 등록 여부를 판별하는 기능을 추가할 계획이다. 현재 RFID는 태그 접촉만으로 열리므로 시연 환경에서만 사용한다.

[저장소 파일 트리와 제출 파일 관리 기준](docs/FILE_TREE.md) · [AI 공동작업 방식](docs/collaboration/README.md)

## 2주차 개발 자료

| 찾는 자료 | 위치 |
|---|---|
| 실측 결과와 보고서 | [TC-01~12와 V-01](docs/week2/README.md) · [개발 이력](docs/RDL_개발이력_및_보고서.md) |
| 웹페이지 | [화면 구성과 메시지](docs/web/README.md) · [HTML·CSS·JavaScript](server/static/) |
| 제어 및 배포 | [Pi 서버](server/) · [Uno 펌웨어](firmware/rdl_door/) · [배포 설정](deploy/) |
| 재현 시험 | [서버 시험](tests/) · [펌웨어 시험](firmware/test/) · [시연 순서](docs/week2/HANDOFF.md) |

## 1. 실물 없이 PC에서 돌려 보기 (SIL 시뮬레이터)
펌웨어 판단 로직(`core.cpp`)을 PC에서 그대로 실행하고, 가상 시리얼로 서버와 연결한다.
가상 시리얼은 POSIX PTY를 사용한다. Windows에서는 WSL의 Linux 환경에서 실행하며, GNU Make와 g++가 필요하다.
```bash
pip install -r requirements.txt
make -C firmware sim
./firmware/build/rdl_sim --link /tmp/rdl-uno --auto      # 터미널 1 — 명령: visitor ok / visitor bad / door open / key 1234#
cp .env.example .env && chmod 600 .env                   # 처음 설정할 때만 실행
python -m server.passwd                                    # 출력값을 .env에 (아래 2-3)
RDL_SERIAL_PORT=/tmp/rdl-uno RDL_COOKIE_SECURE=false RDL_CAMERA=none python -m server   # 터미널 2
# 브라우저: http://127.0.0.1:8000  → 로그인 없이 바로 트윈 화면 (DCR-002)
```

## 2. 라즈베리파이 설치
1. 패키지
   ```bash
   sudo apt install -y python3-venv python3-picamera2 python3-opencv git
   git clone https://github.com/yooyg031/remote_doorlock.git ~/rdl && cd ~/rdl
   python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements.txt
   .venv/bin/python -c 'import cv2; from picamera2 import Picamera2; print(cv2.__version__)'
   ```
   Picamera2는 영상 획득에, OpenCV는 조명과 사람 감지에 사용한다. [Raspberry Pi 카메라 설치 안내](https://www.raspberrypi.com/documentation/accessories/camera-software.html)
   카메라 방문객 판정(VISION-01)은 `.env`의 `RDL_VISION_MODE`로 고른다. 기본 `hog`(기존 전신 검출), `face+hog`(얼굴 검출 우선, 없으면 HOG 보완). 얼굴 검출 모델은 `models/`에 들어 있고 OpenCV 버전에 맞춰 자동 선택된다(4.5.4~4.7은 2022mar, 4.8 이상은 2023mar). 로드에 실패하면 Haar → HOG 순으로 내려가며 `curl -s http://127.0.0.1:8000/api/health`의 `camera.detector`에 실제 방식과 사유가 나온다. Pi 비교 시험 절차는 `python -m tools.vision_bench --help`와 `DIRECTION_NOTE.md`의 VISION-01 리뷰를 따른다.
2. 시리얼 장치 이름 고정 (선택): `sudo cp deploy/99-rdl-uno.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`
3. 설정: 처음 설치할 때 `cp .env.example .env && chmod 600 .env`를 실행하고, `.venv/bin/python -m server.passwd` 출력값을 `.env`에 넣는다. udev 별칭을 사용하지 않으면 `RDL_SERIAL_PORT`를 실제 장치 경로로 지정한다. 예시의 `RDL_LOGIN_REQUIRED=false`는 개발용 기본값이다. 1주차 실물 장입은 `RDL_LOGIN_REQUIRED=true`로 확인했으며, 재현 시 관리자 사용자명과 비밀번호 해시를 설정한다.
4. 자동 실행: `sudo cp deploy/rdl.service /etc/systemd/system/rdl.service` 후 `sudoedit /etc/systemd/system/rdl.service`에서 `User`, `WorkingDirectory`, `ExecStart`를 설치한 계정과 절대 경로에 맞춘다. 해당 계정에 시리얼 장치 접근 권한이 있는지 확인하고 `sudo systemctl daemon-reload && sudo systemctl enable --now rdl`을 실행한다. `systemctl status rdl`과 `curl -fsS http://127.0.0.1:8000/healthz`로 서비스와 통신 상태를 확인한다.
5. 외부 접속 (Tailscale): 서버는 `127.0.0.1:8000`에만 열려 있다. tailnet 안에 HTTPS로 내보낸다.
   ```bash
   sudo tailscale serve --bg 8000
   tailscale serve status                # https://<기기이름>.<tailnet>.ts.net
   ```
   스마트폰에 Tailscale 앱을 설치하고 같은 계정으로 로그인한 뒤 위 주소로 접속한다. `tailscale ping <라즈베리파이>`로 direct 연결 여부를 확인한다.

웹 로그인 없이 실행하면 Pi는 루프백 주소에서만 시작하고, HTTP와 WebSocket의 실제 연결 상대도 루프백이어야 한다. Pi를 Serve 전용으로 운영한다면 `.env`에 `RDL_TAILSCALE_IDENTITY_REQUIRED=true`를 설정해 Tailscale Serve의 사용자 식별 헤더가 없는 요청을 차단할 수 있다. 로컬 `/healthz`는 상태 점검용으로 유지된다. 원격 제어 권한은 tailnet의 Grants 또는 ACL로 제한하고 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)를 사용한다. 공개 Funnel이나 범용 로컬 프록시에 연결하면 루프백 확인만으로 해당 경로의 사용자 권한을 판단할 수 없다.

## 3. 아두이노 업로드
- Arduino IDE 2.x에서 `firmware/rdl_door/rdl_door.ino`를 열고 **Keypad** (Mark Stanley, Alexander Brevig)와 Arduino **Servo** 라이브러리를 설치한다. 보드에서 *Arduino Uno*를 선택하여 업로드한다.
- 리드 스위치 극성 `REED_CLOSED_LEVEL`을 실물로 확인한다. 시제품 초기 PIN은 `1234`이며 개인 PIN은 아래의 일반 모드 키패드 절차로 설정한다.
- 일반용과 벤치용의 Uno 빌드 크기, 시험 결과와 장입 여부는 개발 이력에 기록한다.
- GitHub Actions의 `Arduino Uno builds`에서 일반용 `rdl-uno-normal`과 벤치용 `rdl-uno-bench`의 HEX와 SHA-256을 받는다.

## 4. 시험
```bash
make -C firmware test          # 일반 모드 펌웨어 코어
python -m pytest -q tests      # 프레임 규약 + 시뮬레이터↔서버↔WebSocket 통합
```
통합 시험 내용: 로그인·시도 제한, 원격 열기(서보 중간 각도 전달), 리드 스위치 이벤트, 문짝 열림 시 잠금 거부, 문 미개방 7초 재잠금·문 닫힘 후 2초 자동 잠금, 개발자 인터록, 현장 키패드, 무응답 시 재전송·실패 처리, 기록 API·CSV.

## 5. 주간 개발보고서
```bash
python tools/weekly_report.py --week 1      # → reports/RDL_주간개발보고서_1주차.docx
```
커밋 메시지는 `[RDL-LOC-001] 키패드 PIN 비교 구현` 형식으로 작성한다. 일정 실적은 `docs/progress.json`의 `weeks.<주차>.wbs_actual`에 WBS 번호별로 저장하고, 같은 주차에 시험·이슈·차주 계획을 적는다. [1주차 장입 이력](DIRECTION_NOTE.md#piuno-실물-장입--2026-12-06--codex)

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

일반 모드에서는 4~8자리 숫자 뒤에 #을 누른다. 저장된 PIN이 없는 시제품의 초기값은 1234이며 빌드의 RDL_DEVICE_PIN으로 지정할 수 있다. 저장 후에는 EEPROM의 PIN을 우선한다.

1. 문을 닫고 잠긴 상태에서 A를 누른 뒤 현재 PIN과 #을 입력한다. 인증에 성공해도 설정 중에는 문이 열리지 않는다.
2. 새 PIN과 #을 입력하고 같은 PIN과 #을 한 번 더 입력한다. 마지막 확인 후 짧은 음과 긴 음이 순서대로 울리면 저장이 완료된다. 설정 중 숫자는 화면에 ●로 표시된다.
3. 별표로 취소할 수 있으며 입력 간격이 10초 이상이거나 문이 열리면 설정이 종료된다. 새 번호 불일치, 길이 오류, 저장 실패 시 이전 PIN을 유지한다. 일반 모드에서 현재 PIN을 5회 연속 틀리면 30초간 키패드 입력을 차단한다.
4. 일반·벤치 키패드 인증 실패음은 100 ms씩 5회(간격 100 ms), 성공음은 100 ms 1회와 400 ms 1회(간격 150 ms)다. 벤치 음소거와 문 열림 경보가 우선한다. 일반 PIN과 벤치 PIN은 별도 영역에 저장한다.

벤치 모의 시험은 문짝이 닫힌 상태에서 0°에 도달하면 빨간 LED와 함께 입력을 받는다. 키패드 초기 PIN은 `1234#`이며, 준비 상태에서 언제든 `*23#` 뒤 숫자 1~6자리와 `#`로 시험 PIN을 EEPROM에 저장할 수 있다. 유효 PIN이나 RFID 태그를 받으면 90°로 이동하고 녹색 LED를 0.5초 켠다. 90° 도달 후 10초 안에 문이 열렸다 닫히면 녹색 LED를 5초 켠 뒤 자동 잠금한다. 문을 열지 않은 채 10초가 지나면 자동 잠금한다. 문이 열린 채 10초가 지나면 1초 음을 최대 5회 내고 문이 닫힐 때까지 90°를 유지한다. 경고 중 또는 이후 닫히면 동일한 5초 확인과 자동 잠금을 적용한다.

개발자 모드에서 실물 구동을 허용하면 각도 적용은 0~90°의 지정 위치를 직접 지령하고, 열기와 잠금 버튼은 각각 90°와 0°를 지령한다. 직접 제어 중에는 자동 재잠금, 서보 위치에 따른 LED 자동 전환, 문 열림 경보를 보류한다. 일반 열기·잠금, 유효한 키패드 PIN 또는 RFID 태그 감지 시 일반 제어로 돌아간다. 로그인한 트윈의 실외 패널에는 실제 키 버튼이 실시간으로 표시되며 키 입력값은 기록에 저장하지 않는다.

### 일반 RFID 카드로 개방

Pi에서 SPI를 활성화하고 `python3-spidev`와 `python3-rpi.gpio`를 설치한다. RC522가 호환 태그를 감지하면 접촉당 한 번 일반 `UNLOCK`을 요청한다. 카드 등록과 UID 판독이 필요 없다. Uno가 끊겼거나 다른 구동 명령 처리 중일 때의 접촉은 대기열에 남기지 않는다. 리더 상태와 마지막 처리 결과는 `/api/health`의 `rfid`에서 확인한다.

### Pi와 Uno 구동 명령 호환성

Pi는 `LOCK`, `UNLOCK`, `SERVO`, `SIM` 전에 `LEASE`를 요청한다. Uno가 발급한 허가는 1.5초 동안 한 번 사용할 수 있다. 연결 복구 뒤에도 수신 버퍼에 남을 수 있는 만료 프레임은 Uno가 거절한다. 두 장치를 같은 소스 기준으로 업데이트한다. 구형 Uno가 `LEASE`를 지원하지 않으면 Pi는 구동 명령을 보내지 않는다.

단독 키패드 결선 진단은 `firmware/diagnostics/rdl_keypad_test/rdl_keypad_test.ino`에서 실행한다. 전용 벤치에서 단독 스케치를 올리고 115200 baud 시리얼 모니터의 16개 키 입력 안내를 따른다. 시험이 끝나면 프로젝트 펌웨어를 다시 업로드한다.
