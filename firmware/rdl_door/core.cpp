#include "core.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __AVR__
#include <avr/pgmspace.h>
#define RDL_FORMAT(buf, size, fmt, ...) snprintf_P(buf, size, PSTR(fmt), __VA_ARGS__)
#else
#define RDL_FORMAT snprintf
#endif

// 한글 메시지 (원문 요구 R3의 "문 열림"/"문 닫힘" 문자열 그대로)
static const char* MSG_OPEN = "문 열림";
static const char* MSG_CLOSED = "문 닫힘";

void RdlCore::begin(uint32_t now, SendFn send, const char* pin, bool doorClosed) {
  now_ = now;
  send_ = send;
  const size_t pinLength = strlen(pin);
  memset(pin_, 0, sizeof pin_);
  if (pinLength >= PIN_MIN_LEN && pinLength <= PIN_MAX_LEN &&
      strspn(pin, "0123456789") == pinLength) {
    memcpy(pin_, pin, pinLength);
  }
  doorClosed_ = doorClosed;
  servo_ = target_ = doorClosed ? SERVO_LOCK_DEG : SERVO_UNLOCK_DEG;
  manualServo_ = false;
  motionTone_ = TONE_NONE;
  autoCycle_ = doorClosed ? AUTO_IDLE : AUTO_WAIT_CLOSE;
  autoAt_ = now;
  lastStep_ = now;
  lastRes_[0] = '\0';
  lease_[0] = '\0';
  lastTlmBody_[0] = '\0';
  cancelPinChange();
  doorOpenSince_ = now;
  evt("SYS", "BOOT");
}

// ── 출력 ────────────────────────────────────────────────
Fsm RdlCore::fsm() const {
  if (manualServo_) return F_MANUAL;
  if (lockout_ && servo_ == SERVO_LOCK_DEG && target_ == SERVO_LOCK_DEG) return F_LOCKOUT;
  if (target_ > servo_) return F_UNLOCKING;
  if (target_ < servo_) return F_LOCKING;
  if (servo_ == SERVO_UNLOCK_DEG) return F_UNLOCKED;
  return servo_ == SERVO_LOCK_DEG ? F_LOCKED : F_MANUAL;
}

bool RdlCore::ledG() const {
  if (sim_ != SIM_OFF) {
    if (sim_ == SIM_GREEN) return true;
    return (sim_ == SIM_RELEASING || sim_ == SIM_WAIT_REED) && now_ - simAuthAt_ < BENCH_AUTH_LED_MS;
  }
  if (gBlinkUntil_ > now_) return blink(200);
  if (manualServo_) return heldLedG_;
  return servo_ == SERVO_UNLOCK_DEG && target_ == SERVO_UNLOCK_DEG;
}

bool RdlCore::ledR() const {
  if (sim_ != SIM_OFF) return sim_ == SIM_READY && servo_ == SERVO_LOCK_DEG;
  if (rBlinkUntil_ > now_) return blink(200);
  if (manualServo_) return heldLedR_;
  if (doorAlert_) return blink(250);
  return servo_ == SERVO_LOCK_DEG && target_ == SERVO_LOCK_DEG && doorClosed_;
}

bool RdlCore::buzzer() const {
  if (sim_ != SIM_OFF) {
    if (muted_) return false;
    if (sim_ == SIM_ALARM) return ((now_ - simAt_) / BENCH_ALARM_ON_MS) % 2 == 0;
  }
  if (doorAlert_ && ((now_ - doorAlertAt_) / 250) % 2 == 0) return true;
  const uint32_t toneElapsed = now_ - motionToneAt_;
  if (motionTone_ == PIN_ERROR && toneElapsed < 1000) return toneElapsed % 200 < 100;
  if (motionTone_ == PIN_OK && toneElapsed < 1000)
    return toneElapsed < 100 || (toneElapsed >= 250 && toneElapsed < 650);
  if (motionTone_ == TONE_OPEN && toneElapsed < 1000) {
    if (toneElapsed < 400) return toneElapsed % 200 < 100;
    return toneElapsed >= 500 && (toneElapsed - 500) % 200 < 100;
  }
  if (motionTone_ == TONE_CLOSE && toneElapsed < 700) return toneElapsed % 200 < 100;
  if (sim_ != SIM_OFF) return false;
  if (buzzUntil_ > now_) return true;
  return false;
}

void RdlCore::pinTone(bool success) {
  motionTone_ = success ? PIN_OK : PIN_ERROR;
  motionToneAt_ = now_;
}

void RdlCore::playMotionTone(bool opened) {
  // 인증음 도중 서보가 도착해도 두 패턴을 겹치지 않는다.
  if ((motionTone_ == PIN_OK || motionTone_ == PIN_ERROR) && now_ - motionToneAt_ < 1000) return;
  motionTone_ = opened ? TONE_OPEN : TONE_CLOSE;
  motionToneAt_ = now_;
}

// ── 송신 도우미 ─────────────────────────────────────────
void RdlCore::res(int seq, const char* op, bool ok, const char* msg) {
  char b[RDL_FRAME_MAX];
  RDL_FORMAT(b, sizeof b, "RES,%03d,%s,%s,%s", seq < 0 ? 0 : seq % 1000, op, ok ? "OK" : "ERR", msg);
  if (seq >= 0) { lastSeq_ = seq; strncpy(lastRes_, b, sizeof lastRes_); lastRes_[sizeof lastRes_ - 1] = '\0'; }
  if (send_) send_(b);
  forceTlm_ = true;
}

void RdlCore::evt(const char* src, const char* msg) {
  char b[RDL_FRAME_MAX];
  RDL_FORMAT(b, sizeof b, "EVT,%03u,%s,%s", (unsigned)(eseq_ % 1000), src, msg);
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
    if (src == SRC_REMOTE && pend_.src != SRC_AUTO) { res(seq, "UNLOCK", false, "BUSY"); return; }
    // 현장 개방은 진행 중인 원격 잠금보다 우선한다
    if (pend_.seq >= 0) res(pend_.seq, opName(pend_.op), false, "현장 개방 우선");
    pend_.active = false;
  }
  manualServo_ = false;
  if (servo_ == SERVO_UNLOCK_DEG && target_ == SERVO_UNLOCK_DEG) {   // 이미 열림
    startUnlockWindow();  // 새 인증은 닫힌 문에 새 미개방 대기 시간을 준다.
    if (src == SRC_REMOTE) res(seq, "UNLOCK", true, MSG_OPEN);
    else evt("KEYPAD", MSG_OPEN);
    return;
  }
  startUnlockWindow();
  target_ = SERVO_UNLOCK_DEG;
  pend_.active = true; pend_.src = src; pend_.op = OP_UNLOCK; pend_.seq = seq;
}

void RdlCore::requestLock(Src src, int seq) {
  if (!doorClosed_) {                       // 문짝이 열려 있으면 빗장을 내밀지 않는다
    if (src == SRC_REMOTE) res(seq, "LOCK", false, "문짝 열림");
    else if (src == SRC_KEYPAD) evt("KEYPAD", "문짝 열림");
    return;
  }
  if (pend_.active) {
    if (src == SRC_REMOTE) res(seq, "LOCK", false, "BUSY");
    return;
  }
  manualServo_ = false;
  autoCycle_ = AUTO_IDLE;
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
    if (autoCycle_ == AUTO_WAIT_OPEN) autoAt_ = now_;
    if (s == SRC_REMOTE) res(seq, "UNLOCK", true, MSG_OPEN);
    else if (s == SRC_KEYPAD) evt("KEYPAD", MSG_OPEN);
  } else if (op == OP_LOCK) {
    if (s == SRC_REMOTE) res(seq, "LOCK", true, MSG_CLOSED);
    else if (s == SRC_KEYPAD) evt("KEYPAD", MSG_CLOSED);
    else if (s == SRC_AUTO) evt("AUTO", MSG_CLOSED);
  } else if (op == OP_SERVO) {
    char v[8];
    RDL_FORMAT(v, sizeof v, "%d", servo_);
    res(seq, "SERVO", true, v);
  }
}

// ── 주기 처리 ───────────────────────────────────────────
void RdlCore::tick(uint32_t now) {
  now_ = now;

  // Evaluate the reed interlock before issuing the next step toward lock.
  if (target_ < servo_ && !doorClosed_ && !manualServo_) {
    if (sim_ != SIM_OFF) {
      target_ = SERVO_UNLOCK_DEG;
      if (sim_ == SIM_RETURN) waitForBenchClosure();
    } else {
      startUnlockWindow();
      target_ = SERVO_UNLOCK_DEG;
      if (pend_.active && pend_.seq >= 0) {
        res(pend_.seq, opName(pend_.op), false, "문짝 열림");
      }
      pend_ = {true, SRC_AUTO, OP_UNLOCK, -1};
      evt("DOOR", "잠금 중단");
    }
  }

  // 1) 서보 램프: SERVO_STEP_MS마다 SERVO_STEP_DEG씩

  const int previousServo = servo_;
  while (now_ - lastStep_ >= SERVO_STEP_MS) {
    lastStep_ += SERVO_STEP_MS;
    if (servo_ < target_) { servo_ += SERVO_STEP_DEG; if (servo_ > target_) servo_ = target_; }
    else if (servo_ > target_) { servo_ -= SERVO_STEP_DEG; if (servo_ < target_) servo_ = target_; }
  }
  if (!manualServo_ && servo_ != previousServo &&
      sim_ != SIM_ARMING && sim_ != SIM_STOPPING &&
      (servo_ == SERVO_UNLOCK_DEG || servo_ == SERVO_LOCK_DEG)) {
    playMotionTone(servo_ == SERVO_UNLOCK_DEG);
  }
  if (motionTone_ != TONE_NONE && now_ - motionToneAt_ >= 1000) motionTone_ = TONE_NONE;

  // 3) 동작 완료
  if (pend_.active && servo_ == target_) complete();

  if (sim_ == SIM_OFF) {
    if (doorAlert_ && now_ - doorAlertAt_ >= DOOR_ALERT_MS) doorAlert_ = false;
    if ((pinStep_ != AUTH && (!doorClosed_ || fsm() != F_LOCKED)) ||
        ((pinStep_ != AUTH || klen_) && now_ - normalPinAt_ >= PIN_IDLE_MS))
      cancelPinChange();
    if (relockDelay() == 0) requestLock(SRC_AUTO, -1);
  }

  if (sim_ != SIM_OFF) tickSimulation();

  // 5) 문짝 장시간 열림
  if (sim_ == SIM_OFF && !manualServo_ && !doorClosed_ && !ajarSent_ && now_ - doorOpenSince_ >= AJAR_MS) {
    ajarSent_ = true;
    doorAlertAt_ = now_;
    doorAlert_ = true;
    evt("DOOR", "장시간 열림");
  }

  // 6) 오입력 차단 해제
  if (lockout_ && (int32_t)(now_ - lockoutUntil_) >= 0) {
    lockout_ = false;
    fails_ = 0;
    evt("KEYPAD", "입력 차단 해제");
  }

  // 7) 초음파 세션
  const bool near = distanceFresh_ && dist_ > 0 && dist_ <= US_NEAR_CM;
  // A brief hold is neutral. Sustained loss still ends an abandoned session.
  const bool far = dist_ == US_INVALID_CM || (distanceFresh_ && dist_ > US_FAR_CM);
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
        RDL_FORMAT(m, sizeof m, "세션 종료 %u회 %s", (unsigned)attempts_,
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
  const uint32_t remaining = relockDelay();
  const unsigned relock = remaining == UINT32_MAX ? 0 : (unsigned)((remaining + 999) / 1000);
  const unsigned wait = remaining == UINT32_MAX ? 0 : (autoCycle_ == AUTO_WAIT_LOCK ? 2 : 1);
  char content[64];
  RDL_FORMAT(content, sizeof content, "F=%u,L=%u,S=%d,R=%u,D=%d,K=%u,N=%u,T=%u,G=%u,E=%u,B=%u,W=%u",
           (unsigned)f, servo_ == SERVO_LOCK_DEG && target_ == SERVO_LOCK_DEG ? 1u : 0u, servo_, doorClosed_ ? 0u : 1u, dist_, (unsigned)klen_,
           (unsigned)fails_, relock, ledG() ? 1u : 0u, ledR() ? 1u : 0u, buzzer() ? 1u : 0u, wait);
  bool changed = strcmp(content, lastTlmBody_) != 0;
  uint32_t since = now_ - lastTlm_;
  if (!(force || forceTlm_ || (changed && since >= TLM_MIN_MS) || since >= TLM_IDLE_MS)) return;
  if (since < TLM_MIN_MS && !force && !forceTlm_) return;
  strncpy(lastTlmBody_, content, sizeof lastTlmBody_);
  lastTlmBody_[sizeof lastTlmBody_ - 1] = '\0';
  lastTlm_ = now_;
  forceTlm_ = false;
  char b[RDL_FRAME_MAX];
  RDL_FORMAT(b, sizeof b, "TLM,%03u,%s", (unsigned)(tseq_ % 1000), content);
  tseq_++;
  if (send_) send_(b);
}

// ── 입력 ────────────────────────────────────────────────
void RdlCore::setDoorClosed(bool closed) {
  if (closed == doorClosed_) return;
  doorClosed_ = closed;
  if (sim_ == SIM_RELEASING || sim_ == SIM_WAIT_REED || sim_ == SIM_ALARM || sim_ == SIM_OPEN) {
    if (!closed) { sawReedOpen_ = true; sawReedClose_ = false; }
    if (closed && sawReedOpen_) sawReedClose_ = true;
  }
  forceTlm_ = true;
  if (closed) {
    if (sim_ == SIM_OFF && autoCycle_ == AUTO_WAIT_CLOSE) {
      autoCycle_ = AUTO_WAIT_LOCK;
      autoAt_ = now_;
    }
    ajarSent_ = false;
    doorAlert_ = false;
    evt("DOOR", "문짝 닫힘");
  }
  else {
    doorOpenSince_ = now_;
    if (sim_ == SIM_OFF && autoCycle_ != AUTO_IDLE) autoCycle_ = AUTO_WAIT_CLOSE;
    if (sim_ == SIM_OFF && !manualServo_ && servo_ == SERVO_LOCK_DEG && target_ == SERVO_LOCK_DEG) {
      doorAlertAt_ = now_;
      doorAlert_ = true;
      evt("DOOR", "잠금 위치에서 문 열림");
    } else {
      evt("DOOR", "문짝 열림");
    }
  }
}

void RdlCore::startUnlockWindow() {
  autoAt_ = now_;
  autoCycle_ = doorClosed_ ? AUTO_WAIT_OPEN : AUTO_WAIT_CLOSE;
}

uint32_t RdlCore::relockDelay() const {
  if (manualServo_ || sim_ != SIM_OFF || pend_.active || !doorClosed_ ||
      servo_ != SERVO_UNLOCK_DEG || target_ != SERVO_UNLOCK_DEG) return UINT32_MAX;
  if (autoCycle_ != AUTO_WAIT_OPEN && autoCycle_ != AUTO_WAIT_LOCK) return UINT32_MAX;
  const uint32_t timeout = autoCycle_ == AUTO_WAIT_LOCK ? CLOSED_RELOCK_MS : NO_ENTRY_RELOCK_MS;
  const uint32_t elapsed = now_ - autoAt_;
  return elapsed >= timeout ? 0 : timeout - elapsed;
}

void RdlCore::cancelPinChange() {
  pinStep_ = AUTH;
  memset(candidate_, 0, sizeof candidate_);
  clearPinInput();
}

void RdlCore::clearPinInput() {
  memset(keys_, 0, sizeof keys_);
  klen_ = 0;
  normalPinOverflow_ = false;
}

void RdlCore::invalidateDistance() {
  setDistance(US_INVALID_CM, false);
}

void RdlCore::setDistance(int cm, bool fresh) {
  dist_ = cm;
  distanceFresh_ = fresh;
}

void RdlCore::configureTestPin(const char* saved, void (*save)(const char*)) {
  if (saved[0]) strncpy(testPin_, saved, sizeof testPin_ - 1);
  saveTestPin_ = save;
}

void RdlCore::clearSimulationInput() {
  cancelPinChange();
  prefix_ = 0;
  collectingPin_ = false;
  inputOverflow_ = false;
  inputAt_ = now_;
}

void RdlCore::setSimulation(Simulation phase, const char* status) {
  sim_ = phase;
  simAt_ = now_;
  if (phase == SIM_OFF && muted_) {
    muted_ = false;
    evt("SIM", "MUTE_OFF");
  }
  if (status) evt("SIM", status);
}

const char* RdlCore::simulationUnlock() {
  if (sim_ != SIM_READY || collectingPin_) return "NOT_READY";
  clearSimulationInput();
  sawReedOpen_ = !doorClosed_;
  sawReedClose_ = false;
  target_ = SERVO_UNLOCK_DEG;
  simAuthAt_ = now_;
  setSimulation(SIM_RELEASING, "WAIT_REED");
  return 0;
}

void RdlCore::waitForBenchClosure() {
  sawReedOpen_ = true;
  sawReedClose_ = false;
  target_ = SERVO_UNLOCK_DEG;
  setSimulation(SIM_RELEASING, "WAIT_REED");
}

void RdlCore::tickSimulation() {
  const uint32_t elapsed = now_ - simAt_;
  const uint32_t idle = now_ - inputAt_;
  if (simFails_ >= MAX_FAILS && now_ - simBlockedAt_ >= LOCKOUT_MS) simFails_ = 0;
  if (idle >= PIN_IDLE_MS && (prefix_ || collectingPin_ || klen_ || inputOverflow_)) {
    const bool wasCollecting = collectingPin_;
    clearSimulationInput();
    if (wasCollecting) evt("SIM", "PIN_CANCELLED");
  }
  switch (sim_) {
    case SIM_ARMING:
      if (doorClosed_ && servo_ == SERVO_LOCK_DEG) setSimulation(SIM_READY, "READY");
      else target_ = doorClosed_ ? SERVO_LOCK_DEG : SERVO_UNLOCK_DEG;
      break;
    case SIM_READY:
      if (!doorClosed_) {
        target_ = SERVO_UNLOCK_DEG;
        clearSimulationInput();
        setSimulation(SIM_ARMING, "OPEN");
      }
      break;
    case SIM_RELEASING:
      if (servo_ == SERVO_UNLOCK_DEG) {
        if (doorClosed_ && sawReedClose_) setSimulation(SIM_GREEN, "REED_OK");
        else setSimulation(SIM_WAIT_REED, nullptr);
      }
      break;
    case SIM_WAIT_REED:
      if (doorClosed_ && sawReedClose_) setSimulation(SIM_GREEN, "REED_OK");
      else if (elapsed >= BENCH_REED_WAIT_MS) {
        if (doorClosed_) {
          target_ = SERVO_LOCK_DEG;
          setSimulation(SIM_RETURN, "RETURN");
        } else setSimulation(SIM_ALARM, "REED_TIMEOUT");
      }
      break;
    case SIM_GREEN:
      if (!doorClosed_) waitForBenchClosure();
      else if (elapsed >= BENCH_CLOSED_LED_MS) {
        target_ = SERVO_LOCK_DEG;
        setSimulation(SIM_RETURN, "RETURN");
      }
      break;
    case SIM_ALARM:
      if (doorClosed_ && sawReedClose_) setSimulation(SIM_GREEN, "REED_OK");
      else if (elapsed >= BENCH_ALARM_ON_MS * (2 * BENCH_ALARM_COUNT - 1)) {
        setSimulation(SIM_OPEN, "OPEN");
      }
      break;
    case SIM_OPEN:
      if (doorClosed_ && sawReedClose_) setSimulation(SIM_GREEN, "REED_OK");
      break;
    case SIM_RETURN:
      if (!doorClosed_) waitForBenchClosure();
      else if (servo_ == SERVO_LOCK_DEG) setSimulation(SIM_READY, "READY");
      break;
    case SIM_STOPPING:
      if (servo_ == target_) {
        if (servo_ == SERVO_LOCK_DEG) autoCycle_ = AUTO_IDLE;
        else startUnlockWindow();
        setSimulation(SIM_OFF, "STOP");
      }
      break;
    default: break;
  }
}

void RdlCore::simulationKey(char k) {
  if (sim_ != SIM_READY) return;
  inputAt_ = now_;
  if (k == '*') {
    clearSimulationInput();
    prefix_ = 1;
    return;
  }
  if (prefix_) {
    if (prefix_ == 1 && k == '2') prefix_ = 2;
    else if (prefix_ == 2 && k == '3') prefix_ = 3;
    else {
      const bool enroll = prefix_ == 3 && k == '#';
      clearSimulationInput();
      if (enroll) {
        collectingPin_ = true;
        evt("SIM", "ENTER_PIN");
      }
    }
    return;
  }
  if (simFails_ >= MAX_FAILS && !collectingPin_) return;
  if (k >= '0' && k <= '9') {
    if (klen_ < sizeof testPin_ - 1) keys_[klen_++] = k;
    else inputOverflow_ = true;
    return;
  }
  if (k != '#') { clearSimulationInput(); return; }

  if (collectingPin_) {
    if (klen_ == 0 || inputOverflow_) {
      klen_ = 0;
      memset(keys_, 0, sizeof keys_);
      inputOverflow_ = false;
      evt("SIM", "PIN_LENGTH");
      return;
    }
    memcpy(testPin_, keys_, sizeof testPin_);
    if (saveTestPin_) saveTestPin_(testPin_);
    simFails_ = 0;
    clearSimulationInput();
    evt("SIM", "PIN_SAVED");
    return;
  }

  uint8_t difference = 0;
  for (uint8_t i = 0; i < sizeof testPin_; ++i) difference |= keys_[i] ^ testPin_[i];
  const bool valid = klen_ && !inputOverflow_ && testPin_[0] && difference == 0;
  clearSimulationInput();
  pinTone(valid);
  if (valid) {
    simFails_ = 0;
    if (const char* reason = simulationUnlock()) evt("SIM", reason);
  } else {
    if (++simFails_ >= MAX_FAILS) {
      simBlockedAt_ = now_;
      evt("SIM", "PIN_BLOCKED");
    } else {
      evt("SIM", "PIN_WRONG");
    }
  }
}

void RdlCore::simulationCommand(const char* op, const char* arg, int seq) {
  if (!RDL_BENCH_SERVO) { res(seq, op, false, "BENCH_ONLY"); return; }
  if (!strcmp(arg, "START")) {
    if (sim_ != SIM_OFF || pend_.active) {
      res(seq, op, false, "BUSY");
      return;
    }
    manualServo_ = false;
    autoCycle_ = AUTO_IDLE;
    doorAlert_ = false;
    motionTone_ = TONE_NONE;
    simFails_ = 0;
    clearSimulationInput();
    target_ = doorClosed_ ? SERVO_LOCK_DEG : SERVO_UNLOCK_DEG;
    const bool ready = doorClosed_ && servo_ == SERVO_LOCK_DEG;
    setSimulation(ready ? SIM_READY : SIM_ARMING, "START");
    evt("SIM", ready ? "READY" : doorClosed_ ? "RETURN" : "OPEN");
    res(seq, op, true, "START");
  } else if (!strcmp(arg, "STOP")) {
    if (sim_ != SIM_OFF) {
      clearSimulationInput();
      motionTone_ = TONE_NONE;
      target_ = doorClosed_ ? SERVO_LOCK_DEG : SERVO_UNLOCK_DEG;
      if (servo_ == target_) {
        if (doorClosed_) autoCycle_ = AUTO_IDLE;
        else startUnlockWindow();
        setSimulation(SIM_OFF, "STOP");
        res(seq, op, true, "STOP");
        return;
      }
      setSimulation(SIM_STOPPING, "STOPPING");
      res(seq, op, true, "STOPPING");
      return;
    }
    res(seq, op, true, "STOP");
  } else if (!strcmp(arg, "RFID")) {
    const char* reason = simulationUnlock();
    res(seq, op, !reason, reason ? reason : "WAIT_REED");
    if (reason && sim_ == SIM_READY) evt("SIM", reason);
  } else {
    res(seq, op, false, "ERR_ARG");
  }
}

void RdlCore::onKey(char k) {
  const char digit[] = {k, '\0'};
  const char* indication = digit;
  switch (k) {
    case '*': indication = "STAR"; break;
    case '#': indication = "HASH"; break;
    case 'A': indication = "A"; break;
    case 'B': indication = "B"; break;
    case 'C': indication = "C"; break;
    case 'D': indication = "D"; break;
    default: if (k < '0' || k > '9') return;
  }
  evt("KEYPRESS", (pinStep_ != AUTH || collectingPin_) && k >= '0' && k <= '9' ? "DIGIT" : indication);
  if (sim_ != SIM_OFF) { simulationKey(k); return; }
  if (lockout_) { buzzUntil_ = now_ + 300; return; }
  buzzUntil_ = now_ + 40;  // 키 클릭음
  if (k >= '0' && k <= '9') {
    normalPinAt_ = now_;
    if (klen_ < PIN_MAX_LEN) { keys_[klen_++] = k; keys_[klen_] = '\0'; }
    else normalPinOverflow_ = true;
    return;
  }
  if (k != '#') {
    cancelPinChange();
    if (k == 'D') requestLock(SRC_KEYPAD, -1);
    if (k == 'A' && savePin_ && doorClosed_ && fsm() == F_LOCKED) {
      pinStep_ = CURRENT;
      normalPinAt_ = now_;
    }
    return;
  }
  if (pinStep_ == NEW_PIN || pinStep_ == CONFIRM_PIN) {
    const bool valid = klen_ >= PIN_MIN_LEN && !normalPinOverflow_;
    if (pinStep_ == NEW_PIN && valid) {
      memcpy(candidate_, keys_, sizeof candidate_);
      clearPinInput();
      normalPinAt_ = now_;
      pinStep_ = CONFIRM_PIN;
      return;
    }
    const bool saved = pinStep_ == CONFIRM_PIN && valid && doorClosed_ &&
        fsm() == F_LOCKED && !memcmp(candidate_, keys_, sizeof candidate_) && savePin_(candidate_);
    if (saved) memcpy(pin_, candidate_, sizeof pin_);
    cancelPinChange();
    pinTone(saved);
    evt("KEYPAD", saved ? "PIN_SAVED" : "PIN_CANCELLED");
    return;
  }
  if (!klen_ && !normalPinOverflow_) return;

  // '#': PIN 비교 — 길이와 무관하게 끝까지 비교해 시간 차이를 줄인다
  if (session_ && pinStep_ == AUTH) attempts_++;
  uint8_t diff = 0;
  size_t plen = strlen(pin_);
  for (size_t i = 0; i < PIN_MAX_LEN; i++) {
    char a = i < klen_ ? keys_[i] : 0;
    char b = i < plen ? pin_[i] : 0;
    diff |= (uint8_t)(a ^ b);
  }
  const bool ok = !normalPinOverflow_ && klen_ >= PIN_MIN_LEN && klen_ == plen && diff == 0;
  clearPinInput();
  if (ok) {
    fails_ = 0;
    if (pinStep_ == CURRENT) {
      pinStep_ = NEW_PIN;
      normalPinAt_ = now_;
      pinTone(true);
      return;
    }
    pinTone(true);
    if (session_) sessOk_ = true;
    requestUnlock(SRC_KEYPAD, -1);
    return;
  }
  fails_++;
  cancelPinChange();
  pinTone(false);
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
  RDL_FORMAT(b, sizeof b, "RES,000,-,ERR,%s", code);
  if (send_) send_(b);
}

void RdlCore::onFrame(char* body, uint32_t receivedAt) {
  char* f[6];
  uint8_t n = rdl_split(body, f, 6);
  if (n < 3 || strcmp(f[0], "CMD") != 0 || strlen(f[1]) != 3) { onRxError(RX_BAD_FMT); return; }
  for (int i = 0; i < 3; i++) if (f[1][i] < '0' || f[1][i] > '9') { onRxError(RX_BAD_FMT); return; }
  int seq = atoi(f[1]);
  const char* op = f[2];

  // 같은 번호 재수신(재전송): 재실행하지 않고 직전 결과만 다시 보낸다
  if (seq == lastSeq_ && lastRes_[0]) {
    const size_t opLength = strlen(op);
    if (!strncmp(lastRes_ + 8, op, opLength) && lastRes_[8 + opLength] == ',') {
      if (send_) send_(lastRes_);
      return;
    }
  }
  if (pend_.active && seq == pend_.seq && !strcmp(op, opName(pend_.op))) return;

  if (!strcmp(op, "LEASE")) {
    if (n != 4 || strlen(f[3]) != 8 || strspn(f[3], "0123456789abcdef") != 8) {
      res(seq, op, false, "ERR_ARG");
      return;
    }
    memcpy(lease_, f[3], sizeof lease_);
    leaseAt_ = receivedAt;
    res(seq, op, true, "READY");
    return;
  }
  if (!strcmp(op, "UNLOCK") || !strcmp(op, "LOCK") || !strcmp(op, "SERVO") || !strcmp(op, "SIM")) {
    const bool servoTone = !strcmp(op, "SERVO") && n == 6 && !strcmp(f[4], "BEEP");
    const uint8_t expected = (!strcmp(op, "UNLOCK") || !strcmp(op, "LOCK")) ? 4 : servoTone ? 6 : 5;
    if (n != expected || !lease_[0] || strcmp(f[n - 1], lease_) || receivedAt - leaseAt_ >= CONTROL_LEASE_MS) {
      res(seq, op, false, "ERR_STALE");
      return;
    }
    lease_[0] = '\0';
    --n;
  }

  if (!strcmp(op, "SIM")) {
    if (n == 4) simulationCommand(op, f[3], seq);
    else res(seq, op, false, "ERR_ARG");
    return;
  }
  if (!strcmp(op, "MUTE")) {
    if (sim_ == SIM_OFF) { res(seq, op, false, "SIM_INACTIVE"); return; }
    if (n != 4 || (strcmp(f[3], "ON") && strcmp(f[3], "OFF"))) {
      res(seq, op, false, "ERR_ARG");
      return;
    }
    muted_ = !strcmp(f[3], "ON");
    evt("SIM", muted_ ? "MUTE_ON" : "MUTE_OFF");
    res(seq, op, true, f[3]);
    return;
  }
  if (sim_ != SIM_OFF && strcmp(op, "PING") && strcmp(op, "STATUS") && strcmp(op, "SERVO")) {
    res(seq, op, false, "SIM_ACTIVE");
    return;
  }

  if (!strcmp(op, "PING")) { res(seq, "PING", true, "PONG"); return; }
  if (!strcmp(op, "STATUS")) {
    const Fsm state = fsm();
    res(seq, "STATUS", true, state == F_UNLOCKED ? MSG_OPEN :
        ((state == F_LOCKED || state == F_LOCKOUT) ? MSG_CLOSED : "MOVING_OR_MANUAL"));
    return;
  }
  if (!strcmp(op, "UNLOCK")) { requestUnlock(SRC_REMOTE, seq); return; }
  if (!strcmp(op, "LOCK")) { requestLock(SRC_REMOTE, seq); return; }
  if (!strcmp(op, "SERVO") && n >= 4) {
    const size_t len = strlen(f[3]);
    if (!len || len > 2 || strspn(f[3], "0123456789") != len) {
      res(seq, "SERVO", false, "ERR_ARG"); return;
    }
    const int deg = atoi(f[3]);
    if (deg > SERVO_UNLOCK_DEG || (n == 5 && deg != SERVO_LOCK_DEG && deg != SERVO_UNLOCK_DEG)) {
      res(seq, "SERVO", false, "ERR_ARG"); return;
    }
    if (sim_ != SIM_OFF) {
      clearSimulationInput();
      setSimulation(SIM_OFF, "STOP");
    }
    if (pend_.active && pend_.seq >= 0) {
      res(pend_.seq, opName(pend_.op), false, "직접 제어 우선");
    }
    if (!manualServo_) {
      heldLedG_ = servo_ == SERVO_UNLOCK_DEG && target_ == servo_;
      heldLedR_ = servo_ == SERVO_LOCK_DEG && target_ == servo_ && doorClosed_;
      doorAlert_ = false;
      manualServo_ = true;
    }
    autoCycle_ = AUTO_IDLE;
    motionTone_ = TONE_NONE;
    servo_ = target_ = deg;
    if (n == 5) playMotionTone(deg == SERVO_UNLOCK_DEG);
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
