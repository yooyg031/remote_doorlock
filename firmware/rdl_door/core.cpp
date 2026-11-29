#include "core.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// 한글 메시지 (원문 요구 R3의 "문 열림"/"문 닫힘" 문자열 그대로)
static const char* MSG_OPEN = "문 열림";
static const char* MSG_CLOSED = "문 닫힘";

void RdlCore::begin(uint32_t now, SendFn send, const char* pin) {
  now_ = now;
  send_ = send;
  strncpy(pin_, pin, PIN_MAX_LEN);
  pin_[PIN_MAX_LEN] = '\0';
  servo_ = target_ = SERVO_LOCK_DEG;   // Fail-secure: 항상 잠금 상태로 시작
  lastStep_ = now;
  lastRes_[0] = '\0';
  lastTlmBody_[0] = '\0';
  klen_ = 0;
  keys_[0] = '\0';
  doorClosedAt_ = now;
  evt("SYS", "BOOT");
}

// ── 출력 ────────────────────────────────────────────────
Fsm RdlCore::fsm() const {
  if (lockout_ && servo_ < 45 && target_ < 45) return F_LOCKOUT;
  if (target_ > servo_) return F_UNLOCKING;
  if (target_ < servo_) return F_LOCKING;
  return servo_ >= 45 ? F_UNLOCKED : F_LOCKED;
}

bool RdlCore::ledG() const {
  if (gBlinkUntil_ > now_) return blink(200);
  Fsm f = fsm();
  if (f == F_UNLOCKING || f == F_LOCKING) return blink(150);
  return f == F_UNLOCKED;
}

bool RdlCore::ledR() const {
  if (rBlinkUntil_ > now_) return blink(200);
  if (lockout_) return blink(500);
  if (!doorClosed_ && ajarSent_) return blink(500);
  Fsm f = fsm();
  return f == F_LOCKED || f == F_LOCKOUT;
}

bool RdlCore::buzzer() const {
  if (buzzUntil_ > now_) return true;
  if (buzzPatUntil_ > now_) return (((now_ - buzzPatStart_) / 150) & 1) == 0;  // 150 ms 간격 3회
  return false;
}

// ── 송신 도우미 ─────────────────────────────────────────
void RdlCore::res(int seq, const char* op, bool ok, const char* msg) {
  char b[RDL_FRAME_MAX];
  snprintf(b, sizeof b, "RES,%03d,%s,%s,%s", seq < 0 ? 0 : seq % 1000, op, ok ? "OK" : "ERR", msg);
  if (seq >= 0) { lastSeq_ = seq; strncpy(lastRes_, b, sizeof lastRes_); lastRes_[sizeof lastRes_ - 1] = '\0'; }
  if (send_) send_(b);
  forceTlm_ = true;
}

void RdlCore::evt(const char* src, const char* msg) {
  char b[RDL_FRAME_MAX];
  snprintf(b, sizeof b, "EVT,%03u,%s,%s", (unsigned)(eseq_ % 1000), src, msg);
  eseq_++;
  if (send_) send_(b);
  forceTlm_ = true;
}

static const char* opName(Op op) {
  switch (op) { case OP_UNLOCK: return "UNLOCK"; case OP_LOCK: return "LOCK"; case OP_SERVO: return "SERVO"; default: return "-"; }
}

// ── 개폐 요청 ───────────────────────────────────────────
void RdlCore::requestUnlock(Src src, int seq) {
  if (pend_.active) {
    if (src == SRC_REMOTE) { res(seq, "UNLOCK", false, "BUSY"); return; }
    // 현장 개방은 진행 중인 원격 잠금보다 우선한다
    if (pend_.src == SRC_REMOTE) res(pend_.seq, opName(pend_.op), false, "현장 개방 우선");
    pend_.active = false;
  }
  if (servo_ == SERVO_UNLOCK_DEG && target_ == SERVO_UNLOCK_DEG) {   // 이미 열림
    unlockedAt_ = now_;
    if (src == SRC_REMOTE) res(seq, "UNLOCK", true, MSG_OPEN);
    else evt("KEYPAD", MSG_OPEN);
    return;
  }
  target_ = SERVO_UNLOCK_DEG;
  pend_.active = true; pend_.src = src; pend_.op = OP_UNLOCK; pend_.seq = seq;
}

void RdlCore::requestLock(Src src, int seq) {
  if (!doorClosed_) {                       // 문짝이 열려 있으면 빗장을 내밀지 않는다
    if (src == SRC_REMOTE) res(seq, "LOCK", false, "문짝 열림");
    else if (src == SRC_KEYPAD) { evt("KEYPAD", "문짝 열림"); rBlinkUntil_ = now_ + 600; }
    return;
  }
  if (pend_.active) {
    if (src == SRC_REMOTE) res(seq, "LOCK", false, "BUSY");
    return;
  }
  if (servo_ == SERVO_LOCK_DEG && target_ == SERVO_LOCK_DEG) {       // 이미 잠김
    if (src == SRC_REMOTE) res(seq, "LOCK", true, MSG_CLOSED);
    return;
  }
  target_ = SERVO_LOCK_DEG;
  pend_.active = true; pend_.src = src; pend_.op = OP_LOCK; pend_.seq = seq;
}

void RdlCore::complete() {
  Src s = pend_.src;
  Op op = pend_.op;
  int seq = pend_.seq;
  pend_.active = false;
  if (op == OP_UNLOCK) {
    unlockedAt_ = now_;
    if (s == SRC_REMOTE) { res(seq, "UNLOCK", true, MSG_OPEN); buzzUntil_ = now_ + 120; }
    else if (s == SRC_KEYPAD) { evt("KEYPAD", MSG_OPEN); buzzUntil_ = now_ + 150; }
  } else if (op == OP_LOCK) {
    if (s == SRC_REMOTE) res(seq, "LOCK", true, MSG_CLOSED);
    else if (s == SRC_KEYPAD) evt("KEYPAD", MSG_CLOSED);
    else if (s == SRC_AUTO) evt("AUTO", MSG_CLOSED);
  } else if (op == OP_SERVO) {
    char v[8];
    snprintf(v, sizeof v, "%d", servo_);
    if (servo_ >= 45) unlockedAt_ = now_;
    res(seq, "SERVO", true, v);
  }
}

// ── 주기 처리 ───────────────────────────────────────────
void RdlCore::tick(uint32_t now) {
  now_ = now;

  // 1) 서보 램프: SERVO_STEP_MS마다 SERVO_STEP_DEG씩 — 텔레메트리에 중간 각도가 그대로 나간다
  while (now_ - lastStep_ >= SERVO_STEP_MS) {
    lastStep_ += SERVO_STEP_MS;
    if (servo_ < target_) { servo_ += SERVO_STEP_DEG; if (servo_ > target_) servo_ = target_; }
    else if (servo_ > target_) { servo_ -= SERVO_STEP_DEG; if (servo_ < target_) servo_ = target_; }
  }

  // 2) 잠그는 도중 문짝이 열리면 즉시 되돌린다 (빗장-문틀 충돌 방지)
  if (target_ < servo_ && !doorClosed_) {
    target_ = SERVO_UNLOCK_DEG;
    if (pend_.active) {
      if (pend_.src == SRC_REMOTE) res(pend_.seq, opName(pend_.op), false, "문짝 열림");
      pend_.active = false;
    }
    evt("DOOR", "잠금 중단");
  }

  // 3) 동작 완료
  if (pend_.active && servo_ == target_) complete();

  // 4) 자동 재잠금: 해제 후 RELOCK_MS 경과 + 문짝 닫힘 (문짝이 닫힌 시점부터 다시 셈)
  if (!pend_.active && unlockedLogical() && doorClosed_ && servo_ == target_) {
    uint32_t base = unlockedAt_ > doorClosedAt_ ? unlockedAt_ : doorClosedAt_;
    if (now_ - base >= RELOCK_MS) requestLock(SRC_AUTO, -1);
  }

  // 5) 문짝 장시간 열림
  if (!doorClosed_ && !ajarSent_ && now_ - doorOpenSince_ >= AJAR_MS) {
    ajarSent_ = true;
    evt("DOOR", "장시간 열림");
  }

  // 6) 오입력 차단 해제
  if (lockout_ && (int32_t)(now_ - lockoutUntil_) >= 0) {
    lockout_ = false;
    fails_ = 0;
    evt("KEYPAD", "입력 차단 해제");
  }

  // 7) 초음파 세션
  bool near = dist_ > 0 && dist_ <= US_NEAR_CM;
  bool far = dist_ > US_FAR_CM || dist_ <= 0;
  if (!session_) {
    if (near) {
      if (!nearOn_) { nearOn_ = true; nearSince_ = now_; }
      if (now_ - nearSince_ >= US_ENTER_MS) {
        session_ = true; attempts_ = 0; sessOk_ = false; farOn_ = false; nearOn_ = false;
        evt("ULTRA", "방문객 접근");
      }
    } else nearOn_ = false;
  } else {
    if (far) {
      if (!farOn_) { farOn_ = true; farSince_ = now_; }
      if (now_ - farSince_ >= US_LEAVE_MS) {
        char m[40];
        snprintf(m, sizeof m, "세션 종료 %u회 %s", (unsigned)attempts_,
                 attempts_ == 0 ? "미입력" : (sessOk_ ? "성공" : "실패"));
        session_ = false; farOn_ = false;
        evt("ULTRA", m);
      }
    } else farOn_ = false;
  }

  // 8) 텔레메트리
  telemetry(false);
}

void RdlCore::telemetry(bool force) {
  Fsm f = fsm();
  unsigned relock = 0;
  if (f == F_UNLOCKED && doorClosed_ && !pend_.active) {
    uint32_t base = unlockedAt_ > doorClosedAt_ ? unlockedAt_ : doorClosedAt_;
    uint32_t el = now_ - base;
    relock = el >= RELOCK_MS ? 0 : (unsigned)((RELOCK_MS - el + 999) / 1000);
  }
  char content[64];
  snprintf(content, sizeof content, "F=%u,L=%u,S=%d,R=%u,D=%d,K=%u,N=%u,T=%u,G=%u,E=%u,B=%u",
           (unsigned)f, servo_ < 45 ? 1u : 0u, servo_, doorClosed_ ? 0u : 1u, dist_, (unsigned)klen_,
           (unsigned)fails_, relock, ledG() ? 1u : 0u, ledR() ? 1u : 0u, buzzer() ? 1u : 0u);
  bool changed = strcmp(content, lastTlmBody_) != 0;
  uint32_t since = now_ - lastTlm_;
  if (!(force || forceTlm_ || (changed && since >= TLM_MIN_MS) || since >= TLM_IDLE_MS)) return;
  if (since < TLM_MIN_MS && !force && !forceTlm_) return;
  strncpy(lastTlmBody_, content, sizeof lastTlmBody_);
  lastTlmBody_[sizeof lastTlmBody_ - 1] = '\0';
  lastTlm_ = now_;
  forceTlm_ = false;
  char b[RDL_FRAME_MAX];
  snprintf(b, sizeof b, "TLM,%03u,%s", (unsigned)(tseq_ % 1000), content);
  tseq_++;
  if (send_) send_(b);
}

// ── 입력 ────────────────────────────────────────────────
void RdlCore::setDoorClosed(bool closed) {
  if (closed == doorClosed_) return;
  doorClosed_ = closed;
  if (closed) { doorClosedAt_ = now_; ajarSent_ = false; evt("DOOR", "문짝 닫힘"); }
  else { doorOpenSince_ = now_; evt("DOOR", unlockedLogical() ? "문짝 열림" : "문짝 열림(잠금 중)"); }
}

void RdlCore::setDistance(int cm) { dist_ = cm; }

void RdlCore::onKey(char k) {
  if (lockout_) { buzzUntil_ = now_ + 300; return; }
  buzzUntil_ = now_ + 40;  // 키 클릭음
  if (k >= '0' && k <= '9') {
    if (klen_ < PIN_MAX_LEN) { keys_[klen_++] = k; keys_[klen_] = '\0'; }
    return;
  }
  if (k == '*') { klen_ = 0; keys_[0] = '\0'; return; }
  if (k == 'D') { klen_ = 0; keys_[0] = '\0'; requestLock(SRC_KEYPAD, -1); return; }
  if (k != '#') return;

  // '#': PIN 비교 — 길이와 무관하게 끝까지 비교해 시간 차이를 줄인다
  if (session_) attempts_++;
  uint8_t diff = 0;
  size_t plen = strlen(pin_);
  for (size_t i = 0; i < PIN_MAX_LEN; i++) {
    char a = i < klen_ ? keys_[i] : 0;
    char b = i < plen ? pin_[i] : 0;
    diff |= (uint8_t)(a ^ b);
  }
  bool ok = klen_ >= PIN_MIN_LEN && klen_ == plen && diff == 0;
  memset(keys_, 0, sizeof keys_);
  klen_ = 0;
  if (ok) {
    fails_ = 0;
    if (session_) sessOk_ = true;
    requestUnlock(SRC_KEYPAD, -1);
    return;
  }
  fails_++;
  rBlinkUntil_ = now_ + 900;
  buzzPatStart_ = now_;
  buzzPatUntil_ = now_ + 750;
  evt("KEYPAD", "인증 실패");
  if (fails_ >= MAX_FAILS) {
    lockout_ = true;
    lockoutUntil_ = now_ + LOCKOUT_MS;
    evt("KEYPAD", "입력 차단");
  }
}

// ── 명령 처리 ───────────────────────────────────────────
void RdlCore::onRxError(RxResult r) {
  const char* code = r == RX_BAD_CS ? "ERR_CS" : (r == RX_OVERFLOW ? "ERR_LEN" : "ERR_FMT");
  char b[RDL_FRAME_MAX];
  snprintf(b, sizeof b, "RES,000,-,ERR,%s", code);
  if (send_) send_(b);
}

void RdlCore::onFrame(char* body) {
  char* f[6];
  uint8_t n = rdl_split(body, f, 6);
  if (n < 3 || strcmp(f[0], "CMD") != 0 || strlen(f[1]) != 3) { onRxError(RX_BAD_FMT); return; }
  for (int i = 0; i < 3; i++) if (f[1][i] < '0' || f[1][i] > '9') { onRxError(RX_BAD_FMT); return; }
  int seq = atoi(f[1]);
  const char* op = f[2];

  // 같은 번호 재수신(재전송): 재실행하지 않고 직전 결과만 다시 보낸다
  if (seq == lastSeq_ && lastRes_[0]) { if (send_) send_(lastRes_); return; }
  if (pend_.active && pend_.src == SRC_REMOTE && seq == pend_.seq) return;  // 진행 중 — 완료 시 응답

  if (!strcmp(op, "PING")) { res(seq, "PING", true, "PONG"); return; }
  if (!strcmp(op, "STATUS")) { res(seq, "STATUS", true, unlockedLogical() ? MSG_OPEN : MSG_CLOSED); return; }
  if (!strcmp(op, "UNLOCK")) { requestUnlock(SRC_REMOTE, seq); return; }
  if (!strcmp(op, "LOCK")) { requestLock(SRC_REMOTE, seq); return; }
  if (!strcmp(op, "SERVO") && n >= 4) {
    int deg = atoi(f[3]);
    if (deg < SERVO_LOCK_DEG || deg > SERVO_UNLOCK_DEG) { res(seq, "SERVO", false, "ERR_ARG"); return; }
    if (pend_.active) { res(seq, "SERVO", false, "BUSY"); return; }
    if (deg < 45 && !doorClosed_) { res(seq, "SERVO", false, "문짝 열림"); return; }
    target_ = deg;
    pend_.active = true; pend_.src = SRC_DEV; pend_.op = OP_SERVO; pend_.seq = seq;
    if (servo_ == target_) complete();
    return;
  }
  if (!strcmp(op, "LED") && n >= 4) {
    uint32_t ms = n >= 5 ? (uint32_t)atol(f[4]) : 1500;
    if (ms > 5000) ms = 5000;
    if (f[3][0] == 'G') gBlinkUntil_ = now_ + ms;
    else if (f[3][0] == 'R') rBlinkUntil_ = now_ + ms;
    else { res(seq, "LED", false, "ERR_ARG"); return; }
    res(seq, "LED", true, "ON");
    return;
  }
  if (!strcmp(op, "BUZZ")) {
    uint32_t ms = n >= 4 ? (uint32_t)atol(f[3]) : 300;
    if (ms > 2000) ms = 2000;
    buzzUntil_ = now_ + ms;
    res(seq, "BUZZ", true, "ON");
    return;
  }
  res(seq, op, false, "ERR_CMD");
}
