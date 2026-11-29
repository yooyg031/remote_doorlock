// 펌웨어 코어 PC 단위시험:  make -C firmware test
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "../rdl_door/core.h"
#include "../rdl_door/proto.h"

static std::vector<std::string> out;
static void cap(const char* b) { out.push_back(b); }
static RdlCore c;
static uint32_t t = 0;
static int fails = 0, passes = 0;

#define CHECK(cond, msg) do { if (cond) { passes++; } else { fails++; printf("  FAIL: %s (line %d)\n", msg, __LINE__); } } while (0)

static void run(uint32_t ms) { for (uint32_t i = 0; i < ms; i++) { t++; c.tick(t); } }
static bool has(const char* s) { for (auto& o : out) if (o.find(s) != std::string::npos) return true; return false; }
static void cmd(const char* body) { char b[96]; strcpy(b, body); c.onFrame(b); }
static void keys(const char* s) { for (; *s; s++) { c.onKey(*s); run(50); } }
static void reset() { out.clear(); t = 0; c = RdlCore(); c.begin(0, cap, "1234"); }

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

  // 문짝 닫힘 → 10 s 뒤 자동 재잠금
  c.setDoorClosed(true); run(9000);
  CHECK(c.fsm() == F_UNLOCKED, "닫힌 뒤 9 s: 아직 열림");
  run(1500);
  CHECK(c.fsm() == F_LOCKED && has("EVT") && has("AUTO,문 닫힘"), "자동 재잠금 + EVT AUTO 문 닫힘");

  // 잠그는 도중 문짝 열림 → 중단·되돌림
  reset();
  cmd("CMD,020,UNLOCK"); run(400);
  cmd("CMD,021,LOCK"); run(60);
  c.setDoorClosed(false); run(400);
  CHECK(c.servoDeg() == 90 && has("RES,021,LOCK,ERR,문짝 열림"), "잠금 중 문짝 열림 → 되돌림");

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

  // 초음파 세션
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

  printf("core tests: %d passed, %d failed\n", passes, fails);
  return fails ? 1 : 0;
}
