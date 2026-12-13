// 펌웨어 코어 PC 단위시험:  make -C firmware test
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "../rdl_door/core.h"
#include "../rdl_door/sonar.h"
#include "../rdl_door/proto.h"

static std::vector<std::string> out;
static void cap(const char* b) { out.push_back(b); }
static RdlCore c;
static uint32_t t = 0;
static int fails = 0, passes = 0;

#define CHECK(cond, msg) do { if (cond) { passes++; } else { fails++; printf("  FAIL: %s (line %d)\n", msg, __LINE__); } } while (0)

static void run(uint32_t ms) { for (uint32_t i = 0; i < ms; i++) { t++; c.tick(t); } }
static bool has(const char* s) { for (auto& o : out) if (o.find(s) != std::string::npos) return true; return false; }
static void frame(const char* body) { char b[96]; strcpy(b, body); c.onFrame(b, t); }
static std::string previousMotion;
static void cmd(const char* body) {
  const std::string cmdBody(body);
  const std::string op = cmdBody.substr(8, cmdBody.find(',', 8) - 8);
  if (op != "LOCK" && op != "UNLOCK" && op != "SERVO" && op != "SIM") {
    frame(body);
    return;
  }
  if (cmdBody != previousMotion) frame("CMD,999,LEASE,12345678");
  previousMotion = cmdBody;
  frame((cmdBody + ",12345678").c_str());
}
static void keys(const char* s) { for (; *s; s++) { c.onKey(*s); run(50); } }
static void reset() { out.clear(); previousMotion.clear(); t = 0; c = RdlCore(); c.begin(0, cap, "1234"); }

static std::string savedPin;
static bool savePin(const char* pin) { savedPin = pin; return true; }
static bool saveFailure(const char*) { return false; }

static bool checkTone(bool success) {
  for (int ms = 0; ms < 1050; ++ms) {
    const bool expected = success ? ms < 100 || (ms >= 250 && ms < 650)
                                  : ms < 1000 && ms % 200 < 100;
    if (c.buzzer() != expected) return false;
    run(1);
  }
  return true;
}

int main() {
  // 프레임
  {
    char f[96];
    size_t n = rdl_frame(f, sizeof f, "CMD,012,UNLOCK");
    CHECK(n && !strcmp(f, "@CMD,012,UNLOCK*69\n"), "프레임 인코딩·체크섬");
    LineRx rx; rdl_rx_init(rx); char* body = 0; RxResult r = RX_NONE;
    for (size_t i = 0; i < n; i++) r = rdl_feed(rx, f[i], &body);
    CHECK(r == RX_FRAME && !strcmp(body, "CMD,012,UNLOCK"), "프레임 디코딩");
    const char* bad = "@CMD,012,UNLOCK*68\n"; r = RX_NONE;
    for (const char* p = bad; *p; p++) r = rdl_feed(rx, *p, &body);
    CHECK(r == RX_BAD_CS, "체크섬 오류 검출");
    char longl[200]; memset(longl, 'A', 150); longl[150] = '\n'; longl[151] = 0; r = RX_NONE;
    for (const char* p = longl; *p; p++) r = rdl_feed(rx, *p, &body);
    CHECK(r == RX_OVERFLOW, "길이 초과 검출");
  }

  // 부팅: 잠금 상태 + BOOT 이벤트
  reset();
  CHECK(has("EVT,000,SYS,BOOT"), "BOOT 이벤트");
  CHECK(c.fsm() == F_LOCKED && c.servoDeg() == 0, "잠금 상태로 시작");

  // 원격 열기: 램프 중 UNLOCKING → 완료 시 RES 문 열림
  cmd("CMD,012,UNLOCK");
  run(100);
  CHECK(c.fsm() == F_UNLOCKING && c.servoDeg() > 0 && c.servoDeg() < 90, "서보 램프 중간 각도");
  run(300);
  CHECK(c.servoDeg() == 90 && c.fsm() == F_UNLOCKED, "해제 완료");
  CHECK(has("RES,012,UNLOCK,OK,문 열림"), "RES 문 열림");

  // 재전송(같은 번호): 재실행 없이 직전 결과 재송신
  size_t before = out.size();
  cmd("CMD,012,UNLOCK");
  CHECK(out.size() == before + 1 && out.back().find("RES,012,UNLOCK,OK") != std::string::npos, "중복 번호 재응답");

  // 문짝 열림 → 원격 잠금 거부
  c.setDoorClosed(false); run(10);
  CHECK(has("EVT") && has("문짝 열림"), "문짝 열림 이벤트");
  cmd("CMD,013,LOCK");
  CHECK(has("RES,013,LOCK,ERR,문짝 열림"), "문짝 열림 시 잠금 거부");
  run(20000);
  CHECK(c.fsm() == F_UNLOCKED, "문짝 열린 동안 자동 재잠금 안 함");

  // Closing starts a separate, shorter timer.
  c.setDoorClosed(true); run(CLOSED_RELOCK_MS - 1);
  CHECK(c.fsm() == F_UNLOCKED && has("W=2"), "door closure starts its own countdown");
  run(400);
  CHECK(c.fsm() == F_LOCKED && has("EVT") && has("AUTO,문 닫힘"), "자동 재잠금 + EVT AUTO 문 닫힘");

  // 잠그는 도중 문짝 열림 → 중단·되돌림
  reset();
  cmd("CMD,020,UNLOCK"); run(400);
  cmd("CMD,021,LOCK"); run(60);
  c.setDoorClosed(false);
  const auto interruptedAngle = c.servoDeg();
  run(SERVO_STEP_MS);
  CHECK(c.servoDeg() > interruptedAngle, "next step retracts as soon as the reed opens");
  run(400);
  CHECK(c.servoDeg() == 90 && has("RES,021,LOCK,ERR,문짝 열림"), "잠금 중 문짝 열림 → 되돌림");

  reset();
  cmd("CMD,022,UNLOCK"); run(300);
  run(NO_ENTRY_RELOCK_MS - 1);
  CHECK(c.servoDeg() == 90 && has("W=1"), "unopened door uses the longer countdown");
  run(400);
  CHECK(c.servoDeg() == 0, "unopened door re-locks");
  c.setDoorClosed(false); run(1);
  CHECK(c.servoDeg() == 0 && c.buzzer() && has("잠금 위치에서 문 열림"), "opening at lock position warns without unlocking");

  reset();
  c.begin(0, cap, "1234", false);
  CHECK(c.servoDeg() == 90 && !c.ledR(), "boot with open reed commands retraction");
  run(AJAR_MS);
  CHECK(c.servoDeg() == 90 && c.buzzer() && has("장시간 열림"), "door ajar alerts without locking");
  c.setDoorClosed(true); run(CLOSED_RELOCK_MS - 1);
  c.setDoorClosed(false); run(CLOSED_RELOCK_MS + 400);
  CHECK(c.servoDeg() == 90, "reopening before expiry clears the closing countdown");
  c.setDoorClosed(true); run(CLOSED_RELOCK_MS + 400);
  run(700);
  CHECK(c.servoDeg() == 0 && c.ledR() && !c.buzzer(), "fresh closure re-locks and its tone finishes");

  reset();
  cmd("CMD,024,UNLOCK"); run(300);
  bool openTone = true;
  for (uint32_t ms = 0; ms <= 1000; ++ms) {
    const bool expected = ms < 100 || (ms >= 200 && ms < 300) ||
        (ms >= 500 && ms < 600) || (ms >= 700 && ms < 800) || (ms >= 900 && ms < 1000);
    openTone &= c.buzzer() == expected;
    run(1);
  }
  CHECK(openTone, "opening produces two plus three 100 ms pulses");
  cmd("CMD,025,SERVO,0,BEEP");
  bool closeTone = true;
  for (uint32_t ms = 0; ms <= 700; ++ms) {
    closeTone &= c.buzzer() == (ms < 700 && ms % 200 < 100);
    run(1);
  }
  CHECK(closeTone, "developer lock button produces four 100 ms pulses");
  cmd("CMD,026,SERVO,45"); run(1);
  CHECK(!c.buzzer() && c.servoDeg() == 45, "direct angle application is silent");

  reset();
  keys("12"); run(PIN_IDLE_MS); keys("34#"); run(400);
  CHECK(c.servoDeg() == 0, "expired partial PIN cannot be completed");
  reset();
  c.begin(0, cap, "12345678");
  keys("123456789#"); run(400);
  CHECK(c.servoDeg() == 0, "overlong PIN is never truncated into an accepted credential");
  reset();
  c.begin(0, cap, "");
  keys("1234#"); run(400);
  CHECK(c.servoDeg() == 0, "no device PIN means no local keypad unlock");
  reset();
  c.begin(0, cap, "123456789");
  keys("12345678#"); run(400);
  CHECK(c.servoDeg() == 0, "invalid provisioned PIN fails closed");

  reset();
  keys("9876"); c.onKey('#');
  CHECK(checkTone(false) && c.fsm() == F_LOCKED, "wrong PIN: five short beeps");
  keys("1234"); c.onKey('#');
  CHECK(checkTone(true) && c.fsm() == F_UNLOCKED, "valid PIN: short then long without servo overlap");
  reset();
  c.setPinWriter(savePin);
  keys("A0000#");
  CHECK(c.fails() == 1 && savedPin.empty(), "change requires current PIN");
  keys("A1234#5678#5679#");
  CHECK(savedPin.empty() && c.fsm() == F_LOCKED, "mismatch leaves PIN unchanged");
  keys("A1234#123#");
  CHECK(savedPin.empty() && c.fsm() == F_LOCKED, "reject short PIN");
  keys("A1234#123456789#");
  CHECK(savedPin.empty(), "reject overlong PIN");
  keys("A1234#5678#"); run(PIN_IDLE_MS); keys("5678#");
  CHECK(savedPin.empty() && c.fsm() == F_LOCKED, "timeout cancels change");
  keys("A1234#5678#*5678#");
  CHECK(savedPin.empty(), "star cancels change");
  c.setPinWriter(saveFailure);
  keys("A1234#5678#5678#5678#");
  CHECK(c.fsm() == F_LOCKED, "failed write keeps previous PIN");
  c.setPinWriter(savePin);
  out.clear();
  keys("A1234#09876543#09876543#");
  CHECK(savedPin == "09876543" && c.fsm() == F_LOCKED && has("PIN_SAVED"), "save eight digits including initial zero");
  CHECK(has("KEYPRESS,DIGIT") && !has("KEYPRESS,0") && !has("KEYPRESS,1"), "change digits are masked");
  keys("1234#"); run(350);
  CHECK(c.fsm() == F_LOCKED, "old PIN denied");
  keys("09876543#"); run(350);
  CHECK(c.fsm() == F_UNLOCKED, "new PIN accepted");
  reset();
  c.setPinWriter(savePin);
  for (int i=0; i<5; ++i) keys("A9999#");
  CHECK(c.fsm() == F_LOCKOUT, "change attempts share lockout");

  // 키패드 정상 PIN
  reset();
  keys("1234#"); run(400);
  CHECK(c.fsm() == F_UNLOCKED && has("KEYPAD,문 열림"), "키패드 정상 PIN 해제");

  // 키패드 오입력 5회 → 입력 차단 30 s
  reset();
  for (int i = 0; i < 5; i++) keys("9999#");
  CHECK(has("인증 실패") && has("KEYPAD,입력 차단") && c.fsm() == F_LOCKOUT, "5회 실패 → 입력 차단");
  keys("1234#"); run(400);
  CHECK(c.fsm() == F_LOCKOUT, "차단 중 정상 PIN도 무시");
  run(30000);
  CHECK(has("입력 차단 해제") && c.fsm() == F_LOCKED, "30 s 후 차단 해제");
  cmd("CMD,030,UNLOCK"); run(400);
  CHECK(c.fsm() == F_UNLOCKED, "원격 열기는 정상 동작");

  {
    Sonar sonar;
    sonar.sample(0, 30);
    sonar.sample(100, 31);
    sonar.sample(200, 29);
    CHECK(sonar.distance(200) == 30 && sonar.fresh(), "initial median");
    for (uint32_t ms = 300; ms <= 600; ms += 10) sonar.motion(ms);
    CHECK(!sonar.ready(1049) && !sonar.fresh() && sonar.distance(1049) == 30,
          "closing holds last distance through servo motion and settling");
    sonar.sample(1050, 170);
    sonar.sample(1150, 175);
    sonar.sample(1250, 30);
    CHECK(sonar.distance(1250) == 30 && !sonar.fresh(), "reject two reflected echoes after closure");
    sonar.sample(1350, 31);
    CHECK(sonar.distance(1350) == 31 && sonar.fresh(), "stable distance recovered");
    sonar.sample(1450, US_INVALID_CM);
    CHECK(sonar.distance(1450) == 31 && !sonar.fresh(), "one missed echo does not clear display");
    sonar.sample(1550, 151);
    sonar.sample(1650, 149);
    sonar.sample(1750, 150);
    CHECK(sonar.distance(1750) == 150 && sonar.fresh(), "actual movement accepted after three samples");
    sonar.sample(1850, 5);
    sonar.sample(1950, 6);
    CHECK(sonar.distance(1950) == 150, "two short echoes cannot imply approach");
    sonar.motion(2000);
    CHECK(sonar.distance(3149) == 150 && sonar.distance(3150) == US_INVALID_CM,
          "continuous loss expires last measurement");
    sonar.motion(UINT32_MAX - 200);
    CHECK(!sonar.ready(248) && sonar.ready(249), "settling survives clock rollover");
  }
  reset();
  c.setDistance(30); run(800);
  c.setDistance(30, false); run(1100);
  CHECK(!has("방문객 접근"), "held distance does not start session");
  c.setDistance(30); run(1100);
  c.setDistance(150, false); run(2100);
  CHECK(has("방문객 접근") && !has("세션 종료"), "held distance does not end session");
  c.invalidateDistance(); run(2100);
  CHECK(has("세션 종료"), "sustained range loss ends session");

  // 초음파 세션
  reset();
  c.setDistance(51); run(2100);
  CHECK(!has("방문객 접근"), "51 cm stays outside");
  c.setDistance(50); run(1100);
  CHECK(has("방문객 접근"), "50 cm enters");
  c.setDistance(51); run(1500);
  c.setDistance(50); run(2100);
  CHECK(!has("세션 종료"), "brief crossing does not end session");
  c.setDistance(51); run(2100);
  CHECK(has("세션 종료"), "51 cm ends session");
  reset();
  c.setDistance(35); run(1100);
  CHECK(has("ULTRA,방문객 접근"), "50 cm 이내 1 s → 세션 시작");
  keys("1111#"); keys("1234#");
  c.setDistance(150); run(2100);
  CHECK(has("세션 종료 2회 성공"), "세션 종료 기록 (시도 2회, 성공)");

  // 오류 프레임 · 미정의 명령 · 범위 밖 인자
  reset();
  c.onRxError(RX_BAD_CS);
  CHECK(has("RES,000,-,ERR,ERR_CS"), "체크섬 오류 응답");
  cmd("CMD,040,OPENALL");
  CHECK(has("RES,040,OPENALL,ERR,ERR_CMD"), "미정의 명령 거부");
  cmd("CMD,041,SERVO,120");
  CHECK(has("RES,041,SERVO,ERR,ERR_ARG") && c.servoDeg() == 0, "서보 범위 밖 거부");
  cmd("CMD,042,SERVO,45"); run(200);
  CHECK(c.servoDeg() == 45 && has("RES,042,SERVO,OK,45"), "개발자 서보 각도 지정");
  cmd("CMD,043,PING");
  CHECK(has("RES,043,PING,OK,PONG"), "PING");

  // 텔레메트리: 프레임 길이 한도 이내, 20 Hz 이하
  reset();
  out.clear();
  cmd("CMD,050,UNLOCK"); run(1000);
  int tlm = 0; size_t maxlen = 0;
  for (auto& o : out) if (o.rfind("TLM", 0) == 0) { tlm++; maxlen = o.size() + 5 > maxlen ? o.size() + 5 : maxlen; }
  CHECK(tlm >= 6 && tlm <= 21, "텔레메트리 20 Hz 이하 (1 s 동안)");
  CHECK(maxlen <= RDL_FRAME_MAX, "텔레메트리 프레임 길이 한도");

  reset();
  CHECK(c.ledR() && !c.ledG(), "servo at 0: red");
  c.setDoorClosed(false);
  CHECK(!c.ledG() && has("잠금 위치에서 문 열림"), "reed opening does not indicate unlock");
  c.setDoorClosed(true);
  CHECK(c.ledR() && !c.ledG(), "reed closed: red immediately");
  cmd("CMD,070,UNLOCK"); run(100);
  CHECK(c.servoDeg() < 90 && !c.ledR() && !c.ledG(), "movement does not indicate either endpoint");
  run(300);
  CHECK(c.servoDeg() == 90 && c.ledG() && !c.ledR(), "servo at 90: green");
  c.setDoorClosed(false);
  cmd("CMD,071,SERVO,0"); run(450);
  CHECK(c.servoDeg() == 0 && c.fsm() == F_MANUAL && has("RES,071,SERVO,OK,0"),
        "direct servo reaches target with open reed");
  CHECK(c.ledG() && !c.ledR(), "direct servo preserves automatic LED indication");
  cmd("CMD,072,LOCK"); run(50);
  CHECK(has("RES,072,LOCK,ERR") && c.fsm() == F_MANUAL, "normal lock still checks the reed");
  c.setDoorClosed(true);
  cmd("CMD,073,SERVO,90"); run(400);
  c.setDoorClosed(false); run(100);
  c.setDoorClosed(true); run(NO_ENTRY_RELOCK_MS + 400);
  CHECK(c.servoDeg() == 90 && c.fsm() == F_MANUAL, "manual 90 holds through reed changes and relock timeout");
  cmd("CMD,074,UNLOCK"); run(NO_ENTRY_RELOCK_MS + 400);
  CHECK(c.fsm() == F_LOCKED, "authenticated remote unlock resumes normal relocking from manual 90");
  cmd("CMD,075,SERVO,45"); run(200);
  keys(RDL_DEVICE_PIN "#"); run(400);
  CHECK(c.fsm() == F_UNLOCKED && c.servoDeg() == 90, "initial keypad PIN resumes automatic opening");
  cmd("CMD,076,SERVO,45"); run(50);
  c.setDoorClosed(false); run(400);
  CHECK(c.servoDeg() == 45 && has("RES,076,SERVO,OK,45"), "reed transition does not interrupt direct motion");
  cmd("CMD,077,SERVO,abc"); run(400);
  CHECK(c.servoDeg() == 45 && has("RES,077,SERVO,ERR,ERR_ARG"), "nonnumeric angle is rejected");
  reset();
  c.onKey('9');
  CHECK(has("KEYPRESS,9"), "numeric key identity is available to the panel");
  c.onKey('*');
  CHECK(has("KEYPRESS,STAR"), "asterisk sent in protocol-safe form");

  reset();
  cmd("CMD,080,SIM,START");
#if RDL_BENCH_SERVO
  CHECK(c.ledR() && !c.ledG() && c.servoDeg() == 0 && has("SIM,START"), "simulation starts locked and red");
  keys("*23#1234567#");
  CHECK(has("SIM,PIN_LENGTH") && !has("SIM,PIN_SAVED"), "seventh digit cannot silently truncate");
  keys("029187#");
  CHECK(has("SIM,PIN_SAVED") && !has("029187"), "simulation saves PIN without echoing digits");
  c.setDistance(150);
  keys("029187#"); run(300);
  CHECK(c.servoDeg() == 90 && c.ledG() && !c.ledR(), "valid PIN works at 150 cm");
  run(200);
  CHECK(!c.ledG(), "authentication indication finishes after 500 ms");
  CHECK(!has("SIM,REED_OK"), "already closed reed needs a new closure");
  c.setDoorClosed(false); run(1);
  c.setDoorClosed(true); run(1);
  CHECK(c.ledG() && has("SIM,REED_OK"), "reed closure starts solid green");
  run(BENCH_CLOSED_LED_MS - 1);
  CHECK(c.ledG(), "solid green lasts full 5 seconds");
  run(1);
  CHECK(!c.ledG() && !c.ledR(), "green turns off after five seconds");
  run(300);
  CHECK(c.ledR() && c.servoDeg() == 0 && c.buzzer(), "bench automatically locks after green and plays its closing tone");
  run(700);
  c.onKey('*'); run(2500);
  CHECK(c.ledR() && c.servoDeg() == 0 && !c.buzzer(), "standalone star never moves the servo");
  c.invalidateDistance();
  cmd("CMD,082,SIM,RFID");
  run(300);
  CHECK(c.servoDeg() == 90 && has("SIM,OK,WAIT_REED") && c.buzzer(), "RFID works with no distance and plays its opening tone");
  run(BENCH_REED_WAIT_MS + 300);
  CHECK(c.servoDeg() == 0 && c.ledR() && !has("SIM,REED_TIMEOUT"), "unopened door quietly returns to lock");
  cmd("CMD,181,SIM,RFID"); run(300);
  c.setDoorClosed(false); run(BENCH_REED_WAIT_MS);
  CHECK(has("SIM,REED_TIMEOUT") && c.buzzer(), "alarm starts after 10 seconds");
  for (int pulse = 1; pulse <= BENCH_ALARM_COUNT; ++pulse) {
    CHECK(c.buzzer(), "timeout buzzer pulse is on");
    run(1000);
    CHECK(!c.buzzer(), "timeout buzzer pulse ends after one second");
    if (pulse < BENCH_ALARM_COUNT) run(1000);
  }
  CHECK(c.servoDeg() == 90 && !c.ledR(), "alarm ends while the open door stays unlocked");
  c.setDoorClosed(true); run(1);
  CHECK(c.ledG(), "late closure starts the same green confirmation");
  run(BENCH_CLOSED_LED_MS);
  run(100);
  c.setDoorClosed(false); run(350);
  CHECK(c.servoDeg() == 90, "reopening during bench lock retracts the servo");
  c.setDoorClosed(true); run(BENCH_CLOSED_LED_MS + 320);
  CHECK(c.ledR() && c.servoDeg() == 0, "second closure automatically returns to bench ready");
  cmd("CMD,083,MUTE,ON");
  cmd("CMD,084,SIM,RFID"); run(300);
  c.setDoorClosed(false); run(BENCH_REED_WAIT_MS);
  CHECK(!c.buzzer(), "mute suppresses timeout buzzer");
  c.setDoorClosed(true); run(1);
  cmd("CMD,085,SIM,STOP"); run(350);
  CHECK(c.servoDeg() == 0 && has("SIM,STOP"), "ending simulation restores normal path");
  cmd("CMD,086,BUZZ,300");
  CHECK(c.buzzer() && has("SIM,MUTE_OFF"), "ending simulation restores buzzer");
  cmd("CMD,087,MUTE,OFF");
  CHECK(has("RES,087,MUTE,ERR,SIM_INACTIVE"), "normal mode rejects simulation mute");

  reset();
  c.setDoorClosed(false);
  cmd("CMD,088,SIM,START");
  run(350);
  CHECK(has("RES,088,SIM,OK,START") && c.servoDeg() == 90 && !c.ledR(),
        "starting bench from an open reed waits at the unlocked position");
  c.setDoorClosed(true); run(350);
  CHECK(c.ledR() && c.servoDeg() == 0, "bench startup reaches ready after safe closure");
  cmd("CMD,089,SIM,RFID"); run(300);
  c.setDoorClosed(false); run(BENCH_REED_WAIT_MS + 9000);
  CHECK(c.servoDeg() == 90, "simulation timeout leaves an open door unlocked");
  run(AJAR_MS);
  cmd("CMD,090,SIM,STOP"); run(10);
  CHECK(c.servoDeg() == 90 && has("RES,090,SIM,OK,STOP"), "stop with an open door exits without locking");
  CHECK(c.buzzer() && has("장시간 열림"), "long-open warning resumes when leaving simulation");

  reset();
  cmd("CMD,091,SIM,START");
  cmd("CMD,092,SIM,RFID"); run(300);
  cmd("CMD,093,SIM,STOP"); run(100);
  CHECK(has("RES,093,SIM,OK,STOPPING") && c.servoDeg() < 90, "stop acknowledges before restoration finishes");
  c.setDoorClosed(false); run(350);
  CHECK(c.servoDeg() == 90 && has("SIM,STOP"), "reopening cancels simulation stop movement toward lock");
#else
  CHECK(has("SIM,ERR,BENCH_ONLY") && c.servoDeg() == 0, "production build rejects simulation");
#endif

  reset();
  cmd("CMD,094,UNLOCK"); run(350);
  c.setDoorClosed(false); run(10);
  c.setDoorClosed(true); run(CLOSED_RELOCK_MS - 100);
  cmd("CMD,095,UNLOCK"); run(150);
  CHECK(c.servoDeg() == 90 && has("W=1"), "fresh unlock after closure starts a new no-entry window");
  run(NO_ENTRY_RELOCK_MS - 250);
  cmd("CMD,095,UNLOCK"); run(450);
  CHECK(c.servoDeg() == 0, "retry of the same unlock does not extend the window");

  reset();
  frame("CMD,100,LEASE,01234567");
  t += CONTROL_LEASE_MS;  // 장치 루프가 멈췄다가 구동 프레임을 처리하는 경우
  frame("CMD,101,UNLOCK,01234567");
  run(400);
  CHECK(c.servoDeg() == 0 && has("RES,101,UNLOCK,ERR,ERR_STALE"), "expired motion frame cannot unlock");
  frame("CMD,102,LEASE,89abcdef");
  frame("CMD,103,UNLOCK,89abcdef"); run(400);
  CHECK(c.servoDeg() == 90, "fresh lease permits motion after expiration");
  frame("CMD,104,LOCK,89abcdef"); run(400);
  CHECK(c.servoDeg() == 90 && has("RES,104,LOCK,ERR,ERR_STALE"), "a lease only authorizes one motion frame");

  printf("core tests: %d passed, %d failed\n", passes, fails);
  return fails ? 1 : 0;
}
