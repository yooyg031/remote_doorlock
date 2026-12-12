// RDL 도어 제어 코어 — 상태머신, 서보 램프, 자동 재잠금, 키패드 인증, 초음파 세션, 텔레메트리
// Arduino API에 의존하지 않는다. 하드웨어 입출력은 rdl_door.ino(실물)와 firmware/sim(PC 시뮬레이터)이 담당한다.
#pragma once
#include <stdint.h>
#include "config.h"
#include "proto.h"

enum Fsm : uint8_t { F_LOCKED = 0, F_UNLOCKING = 1, F_UNLOCKED = 2, F_LOCKING = 3, F_LOCKOUT = 4, F_MANUAL = 5 };
enum Src : uint8_t { SRC_NONE = 0, SRC_REMOTE, SRC_KEYPAD, SRC_AUTO, SRC_DEV };
enum Op  : uint8_t { OP_NONE = 0, OP_UNLOCK, OP_LOCK, OP_SERVO };

typedef void (*SendFn)(const char* body);   // body만 넘기면 호출 측이 프레임으로 감싸 송신

class RdlCore {
 public:
  void begin(uint32_t now, SendFn send, const char* pin, bool doorClosed = true);
  void tick(uint32_t now);                 // 매 루프 호출
  void onFrame(char* body, uint32_t receivedAt);  // 프레임 처리 시점의 장치 시각
  void onRxError(RxResult r);
  void onKey(char k);
  void setPinWriter(bool (*save)(const char*)) { savePin_ = save; }
  void configureTestPin(const char* saved, void (*save)(const char*));
  void invalidateDistance();
  void setDoorClosed(bool closed);         // 디바운스된 리드 스위치 값
  void setDistance(int cm, bool fresh = true);                // 초음파 거리 (측정 실패 = US_INVALID_CM)

  // 출력 — 호출 측이 실제 핀에 반영
  int  servoDeg() const { return servo_; }
  bool ledG() const;
  bool ledR() const;
  bool buzzer() const;
  Fsm  fsm() const;
  bool doorClosed() const { return doorClosed_; }
  uint8_t keyCount() const { return klen_; }
  uint8_t fails() const { return fails_; }

 private:
  enum Simulation : uint8_t { SIM_OFF, SIM_ARMING, SIM_READY, SIM_RELEASING, SIM_WAIT_REED,
                              SIM_GREEN, SIM_ALARM, SIM_OPEN, SIM_RETURN, SIM_STOPPING };
  enum AutoCycle : uint8_t { AUTO_IDLE, AUTO_WAIT_OPEN, AUTO_WAIT_CLOSE, AUTO_WAIT_LOCK };
  void tickSimulation();
  void simulationKey(char k);
  void simulationCommand(const char* op, const char* arg, int seq);
  const char* simulationUnlock();
  void clearSimulationInput();
  void setSimulation(Simulation phase, const char* status);
  void waitForBenchClosure();

  void requestUnlock(Src src, int seq);
  void requestLock(Src src, int seq);
  void playMotionTone(bool opened);
  void complete();
  uint32_t relockDelay() const;
  void startUnlockWindow();
  void clearPinInput();
  void cancelPinChange();
  void pinTone(bool success);
  enum PinStep : uint8_t { AUTH, CURRENT, NEW_PIN, CONFIRM_PIN };
  PinStep pinStep_ = AUTH;
  char candidate_[PIN_MAX_LEN + 1] = {};
  bool (*savePin_)(const char*) = nullptr;
  void res(int seq, const char* op, bool ok, const char* msg);
  void evt(const char* src, const char* msg);
  void telemetry(bool force);
  bool blink(uint32_t period) const { return ((now_ / period) & 1) == 0; }

  SendFn send_ = 0;
  uint32_t now_ = 0;
  char pin_[PIN_MAX_LEN + 1];

  // 서보
  int servo_ = SERVO_LOCK_DEG, target_ = SERVO_LOCK_DEG;
  uint32_t lastStep_ = 0;
  bool manualServo_ = false;
  bool heldLedG_ = false, heldLedR_ = false;

  // 진행 중 동작
  struct { bool active; Src src; Op op; int seq; } pend_ = {false, SRC_NONE, OP_NONE, -1};
  int lastSeq_ = -1;
  char lastRes_[RDL_FRAME_MAX];
  uint32_t leaseAt_ = 0;
  char lease_[9] = {};

  // 문짝 · 재잠금
  bool doorClosed_ = true, ajarSent_ = false;
  AutoCycle autoCycle_ = AUTO_IDLE;
  uint32_t doorAlertAt_ = 0;
  bool doorAlert_ = false;
  uint32_t autoAt_ = 0, doorOpenSince_ = 0;

  // 키패드
  char keys_[PIN_MAX_LEN + 1];
  uint8_t klen_ = 0, fails_ = 0;
  bool normalPinOverflow_ = false;
  uint32_t normalPinAt_ = 0;
  bool lockout_ = false;
  uint32_t lockoutUntil_ = 0;

  // 초음파 세션
  Simulation sim_ = SIM_OFF;
  bool muted_ = false;
  bool collectingPin_ = false, inputOverflow_ = false;
  bool sawReedOpen_ = false, sawReedClose_ = false;
  uint8_t prefix_ = 0, simFails_ = 0;
  uint32_t simAt_ = 0, inputAt_ = 0, simAuthAt_ = 0, simBlockedAt_ = 0;
  char testPin_[7] = RDL_DEFAULT_PIN;
  void (*saveTestPin_)(const char*) = 0;

  int dist_ = US_INVALID_CM;
  bool distanceFresh_ = false;
  bool session_ = false, nearOn_ = false, farOn_ = false, sessOk_ = false;
  uint32_t nearSince_ = 0, farSince_ = 0;
  uint8_t attempts_ = 0;

  // 표시
  uint32_t gBlinkUntil_ = 0, rBlinkUntil_ = 0, buzzUntil_ = 0;
  enum MotionTone : uint8_t { TONE_NONE, TONE_OPEN, TONE_CLOSE, PIN_OK, PIN_ERROR };
  MotionTone motionTone_ = TONE_NONE;
  uint32_t motionToneAt_ = 0;

  // 일련번호 · 텔레메트리
  uint16_t eseq_ = 0, tseq_ = 0;
  uint32_t lastTlm_ = 0;
  char lastTlmBody_[64];
  bool forceTlm_ = true;
};
