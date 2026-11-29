// RDL 원격 디지털 도어락 — 아두이노 UNO 펌웨어
// 하드웨어 입출력만 담당하고, 판단은 RdlCore(core.cpp)가 한다.
// 필요 라이브러리: Servo (Arduino 기본), Keypad (Mark Stanley, Alexander Brevig)
#include <Servo.h>
#include <Keypad.h>
#include "config.h"
#include "proto.h"
#include "core.h"

static const byte ROWS = 4, COLS = 4;
static char keymap[ROWS][COLS] = {
  {'1', '2', '3', 'A'},
  {'4', '5', '6', 'B'},
  {'7', '8', '9', 'C'},
  {'*', '0', '#', 'D'}};
static byte rowPins[ROWS] = {PIN_KEY_R1, PIN_KEY_R2, PIN_KEY_R3, PIN_KEY_R4};
static byte colPins[COLS] = {PIN_KEY_C1, PIN_KEY_C2, PIN_KEY_C3, PIN_KEY_C4};
static Keypad keypad = Keypad(makeKeymap(keymap), rowPins, colPins, ROWS, COLS);

static Servo servo;
static RdlCore core;
static LineRx rx;
static int lastServo = -1;

// 리드 스위치 디바운스
static bool reedStable = true;
static bool reedRaw = true;
static uint32_t reedChangedAt = 0;
static uint32_t lastUs = 0;

static void sendBody(const char* body) {
  char out[RDL_FRAME_MAX + 1];
  size_t n = rdl_frame(out, sizeof out, body);
  if (n) Serial.write((const uint8_t*)out, n);
}

static int readDistanceCm() {
  digitalWrite(PIN_US_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_US_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_US_TRIG, LOW);
  unsigned long us = pulseIn(PIN_US_ECHO, HIGH, US_TIMEOUT_US);
  if (us == 0) return US_INVALID_CM;
  return (int)(us / 58UL);
}

static bool readReedClosed() { return digitalRead(PIN_REED) == REED_CLOSED_LEVEL; }

void setup() {
  Serial.begin(RDL_BAUD);
  pinMode(PIN_LED_G, OUTPUT);
  pinMode(PIN_LED_R, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_US_TRIG, OUTPUT);
  pinMode(PIN_US_ECHO, INPUT);
  pinMode(PIN_REED, INPUT_PULLUP);
  servo.attach(PIN_SERVO);
  servo.write(SERVO_LOCK_DEG);
  lastServo = SERVO_LOCK_DEG;
  rdl_rx_init(rx);
  reedRaw = reedStable = readReedClosed();
  uint32_t now = millis();
  core.begin(now, sendBody, RDL_DEFAULT_PIN);
  core.setDoorClosed(reedStable);
}

void loop() {
  uint32_t now = millis();

  // ① 시리얼 명령 — 가장 먼저 처리
  while (Serial.available() > 0) {
    char* body = 0;
    RxResult r = rdl_feed(rx, (char)Serial.read(), &body);
    if (r == RX_FRAME) core.onFrame(body);
    else if (r != RX_NONE) core.onRxError(r);
  }

  // ② 키패드
  char k = keypad.getKey();
  if (k) core.onKey(k);

  // ③ 리드 스위치 (디바운스)
  bool raw = readReedClosed();
  if (raw != reedRaw) { reedRaw = raw; reedChangedAt = now; }
  if (reedRaw != reedStable && now - reedChangedAt >= REED_DEBOUNCE_MS) {
    reedStable = reedRaw;
    core.setDoorClosed(reedStable);
  }

  // ④ 초음파 (100 ms 주기, pulseIn 최대 12 ms)
  if (now - lastUs >= US_PERIOD_MS) {
    lastUs = now;
    core.setDistance(readDistanceCm());
  }

  // ⑤~⑦ 서보 램프 · 상태머신 · 텔레메트리
  core.tick(millis());

  // 출력 반영
  int deg = core.servoDeg();
  if (deg != lastServo) { servo.write(deg); lastServo = deg; }
  digitalWrite(PIN_LED_G, core.ledG() ? HIGH : LOW);
  digitalWrite(PIN_LED_R, core.ledR() ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, core.buzzer() ? HIGH : LOW);
}
