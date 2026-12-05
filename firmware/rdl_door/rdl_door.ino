// RDL 원격 디지털 도어락 — 아두이노 UNO 펌웨어
// 하드웨어 입출력만 담당하고, 판단은 RdlCore(core.cpp)가 한다.
// 필요 라이브러리: Servo (Arduino 기본), Keypad (Mark Stanley, Alexander Brevig)
#include <Servo.h>
#include <Keypad.h>
#include "config.h"
#include "proto.h"
#include "core.h"
#if RDL_BENCH_SERVO
#include <EEPROM.h>
#endif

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
static uint32_t servoChangedAt = 0;
static const uint16_t SONAR_SETTLE_MS = 450;
static uint8_t distanceCount = 0;
static int distanceSamples[3];

static void publishDistance(int cm) {
  if (cm < 2 || cm >= US_INVALID_CM) {
    distanceCount = 0;
    core.invalidateDistance();
    return;
  }
  if (distanceCount < 3) {
    distanceSamples[distanceCount++] = cm;
    if (distanceCount < 3) return;
  } else {
    distanceSamples[0] = distanceSamples[1];
    distanceSamples[1] = distanceSamples[2];
    distanceSamples[2] = cm;
  }
  const int a = distanceSamples[0], b = distanceSamples[1], c = distanceSamples[2];
  const int lower = a < b ? a : b;
  const int upper = a > b ? a : b;
  core.setDistance(c < lower ? lower : (c > upper ? upper : c));
}

#if RDL_BENCH_SERVO
struct TestPinRecord {
  uint8_t marker;
  uint8_t generation;
  char digits[7];
  uint8_t checksum;
};

static uint8_t pinChecksum(const TestPinRecord& record);
static bool validTestPin(const TestPinRecord& record);

static uint8_t testPinSlot = 1;
static uint8_t testPinGeneration = 0;

static uint8_t pinChecksum(const TestPinRecord& record) {
  uint8_t check = record.generation;
  for (char digit : record.digits) {
    check ^= (uint8_t)digit;
    for (uint8_t bit = 0; bit < 8; ++bit) {
      check = (check & 0x80) ? (check << 1) ^ 0x07 : check << 1;
    }
  }
  return check;
}

static bool validTestPin(const TestPinRecord& record) {
  if (record.marker != 0xA7 || record.checksum != pinChecksum(record) ||
      !record.digits[0] || record.digits[6]) return false;
  bool ended = false;
  for (char digit : record.digits) {
    if (!digit) ended = true;
    else if (ended || digit < '0' || digit > '9') return false;
  }
  return true;
}

static void saveTestPin(const char* pin) {
  TestPinRecord record = {};
  record.generation = testPinGeneration + 1;
  memcpy(record.digits, pin, sizeof record.digits);
  record.checksum = pinChecksum(record);
  uint8_t slot = 1 - testPinSlot;
  const int address = slot * sizeof record;
  EEPROM.update(address, 0);
  EEPROM.put(address, record);
  EEPROM.update(address, 0xA7);
  testPinSlot = slot;
  testPinGeneration = record.generation;
}

static void setupTestPin() {
  TestPinRecord first, second;
  EEPROM.get(0, first);
  EEPROM.get(sizeof first, second);
  const bool firstValid = validTestPin(first);
  const bool secondValid = validTestPin(second);
  if (!firstValid && !secondValid) {
    core.configureTestPin("", saveTestPin);
    return;
  }
  const uint8_t difference = second.generation - first.generation;
  testPinSlot = secondValid && (!firstValid || (difference && difference < 128)) ? 1 : 0;
  const TestPinRecord& record = testPinSlot ? second : first;
  testPinGeneration = record.generation;
  core.configureTestPin(record.digits, saveTestPin);
}
#endif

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
  rdl_rx_init(rx);
  // Require continuous closed readings before starting with the bolt extended.
  reedStable = true;
  for (uint8_t i = 0; i < REED_DEBOUNCE_MS; ++i) {
    if (!readReedClosed()) reedStable = false;
    delay(1);
  }
  reedRaw = readReedClosed();
  reedStable = reedStable && reedRaw;
  uint32_t now = millis();
  reedChangedAt = now;
  core.begin(now, sendBody, RDL_DEVICE_PIN, reedStable);
  lastServo = core.servoDeg();
  servo.write(lastServo);
  servo.attach(PIN_SERVO);
  servoChangedAt = now;
#if RDL_BENCH_SERVO
  setupTestPin();
#endif
}

void loop() {
  uint32_t now = millis();

  // ① 시리얼 명령 — 가장 먼저 처리
  while (Serial.available() > 0) {
    char* body = 0;
    RxResult r = rdl_feed(rx, (char)Serial.read(), &body);
    if (r == RX_FRAME) core.onFrame(body, millis());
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
  core.tick(millis());

  const int deg = core.servoDeg();
  if (deg != lastServo) {
    servo.write(deg);
    lastServo = deg;
    servoChangedAt = millis();
    distanceCount = 0;
    core.invalidateDistance();
  }
  if (now - lastUs >= US_PERIOD_MS && millis() - servoChangedAt >= SONAR_SETTLE_MS) {
    lastUs = now;
    publishDistance(readDistanceCm());
  }
  digitalWrite(PIN_LED_G, core.ledG() ? HIGH : LOW);
  digitalWrite(PIN_LED_R, core.ledR() ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, core.buzzer() ? HIGH : LOW);
}
