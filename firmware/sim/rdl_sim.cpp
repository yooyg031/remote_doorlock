// RDL SIL 시뮬레이터 — 펌웨어 코어(core.cpp, proto.cpp)를 PC에서 그대로 돌리고
// 가상 시리얼(pty)로 라즈베리파이 서버와 통신한다. 실물 없이 서버·디지털 트윈을 시험할 때 쓴다.
//
//   ./build/rdl_sim --link /tmp/rdl-uno [--auto]
//   서버: RDL_SERIAL_PORT=/tmp/rdl-uno
//
// 표준입력 명령 (물리 입력 흉내):
//   door open | door close     리드 스위치
//   dist <cm>                  초음파 거리
//   key <문자열>               키패드 입력 (예: key 1234#)
//   visitor ok | visitor bad   방문객 접근 → PIN 입력 → 이탈 시나리오
//   quit
// --auto: 원격/키패드로 열리면 1 s 뒤 문짝 열림, 2.5 s 뒤 닫힘 (사람이 지나가는 상황)
#include <fcntl.h>
#include <poll.h>
#include <pty.h>
#include <termios.h>
#include <unistd.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include "../rdl_door/core.h"
#include "../rdl_door/proto.h"

static int masterFd = -1;
static RdlCore core;
static LineRx rx;

static uint32_t nowMs() {
  using namespace std::chrono;
  static auto t0 = steady_clock::now();
  return (uint32_t)duration_cast<milliseconds>(steady_clock::now() - t0).count();
}

static void sendBody(const char* body) {
  char out[RDL_FRAME_MAX + 1];
  size_t n = rdl_frame(out, sizeof out, body);
  if (n && masterFd >= 0) { ssize_t w = write(masterFd, out, n); (void)w; }
  if (strncmp(body, "TLM", 3) != 0) fprintf(stderr, "[sim] → %s", out);
}

// 예약 동작 (시간 기반 스크립트)
struct Action { uint32_t at; std::string cmd; };
static std::deque<Action> plan;
static void schedule(uint32_t delay, const std::string& cmd) {
  uint32_t at = nowMs() + delay;
  auto it = plan.begin();
  while (it != plan.end() && it->at <= at) ++it;
  plan.insert(it, Action{at, cmd});
}

static void apply(const std::string& line) {
  char a[32] = {0}, b[64] = {0};
  int n = sscanf(line.c_str(), "%31s %63s", a, b);
  if (n < 1) return;
  std::string c = a;
  if (c == "door") core.setDoorClosed(std::string(b) != "open");
  else if (c == "dist" && n == 2) core.setDistance(atoi(b));
  else if (c == "key" && n == 2) {
    uint32_t d = 0;
    for (const char* p = b; *p; p++, d += 300) schedule(d, std::string("k ") + *p);
  } else if (c == "k" && n == 2) core.onKey(b[0]);
  else if (c == "visitor") {
    bool ok = std::string(b) != "bad";
    // 50 cm 밖에서 다가와 35 cm에 멈춤 → 1.5 s 뒤 입력 → 이탈
    for (int i = 0; i <= 10; i++) schedule(i * 100, "dist " + std::to_string(140 - i * 10 - (i == 10 ? -5 : 0)));
    schedule(2600, std::string("key ") + (ok ? "1234#" : "9999#"));
    if (ok) { schedule(5200, "door open"); schedule(7200, "door close"); }
    for (int i = 0; i <= 10; i++) schedule(8000 + i * 100, "dist " + std::to_string(35 + i * 11));
  } else if (c == "quit") exit(0);
  else fprintf(stderr, "[sim] 알 수 없는 명령: %s\n", line.c_str());
}

int main(int argc, char** argv) {
  const char* link = nullptr;
  bool autoDoor = false;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--link") && i + 1 < argc) link = argv[++i];
    else if (!strcmp(argv[i], "--auto")) autoDoor = true;
  }
  int slaveFd = -1;
  char name[128];
  if (openpty(&masterFd, &slaveFd, name, nullptr, nullptr) != 0) { perror("openpty"); return 1; }
  struct termios tio;
  tcgetattr(slaveFd, &tio);
  cfmakeraw(&tio);
  tcsetattr(slaveFd, TCSANOW, &tio);
  if (link) { unlink(link); if (symlink(name, link) != 0) perror("symlink"); }
  printf("RDL_SIM_PORT=%s\n", link ? link : name);
  fflush(stdout);
  fcntl(masterFd, F_SETFL, O_NONBLOCK);
  fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);

  rdl_rx_init(rx);
  core.begin(nowMs(), sendBody, RDL_DEFAULT_PIN);
  core.setDistance(US_INVALID_CM);

  std::string inLine;
  Fsm lastFsm = core.fsm();
  for (;;) {
    struct pollfd p[2] = {{masterFd, POLLIN, 0}, {STDIN_FILENO, POLLIN, 0}};
    poll(p, 2, 1);
    char buf[256];
    ssize_t n;
    while ((n = read(masterFd, buf, sizeof buf)) > 0) {
      for (ssize_t i = 0; i < n; i++) {
        char* body = nullptr;
        RxResult r = rdl_feed(rx, buf[i], &body);
        if (r == RX_FRAME) { fprintf(stderr, "[sim] ← @%s\n", body); core.onFrame(body, nowMs()); }
        else if (r != RX_NONE) core.onRxError(r);
      }
    }
    while ((n = read(STDIN_FILENO, buf, sizeof buf)) > 0) {
      for (ssize_t i = 0; i < n; i++) {
        if (buf[i] == '\n') { apply(inLine); inLine.clear(); } else inLine += buf[i];
      }
    }
    while (!plan.empty() && plan.front().at <= nowMs()) { std::string c = plan.front().cmd; plan.pop_front(); apply(c); }
    core.tick(nowMs());
    Fsm f = core.fsm();
    if (autoDoor && lastFsm != F_UNLOCKED && f == F_UNLOCKED && core.doorClosed()) {
      schedule(1000, "door open");
      schedule(2500, "door close");
    }
    lastFsm = f;
  }
}
