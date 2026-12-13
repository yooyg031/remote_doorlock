// RDL 원격 디지털 도어락 — 펌웨어 설정값
// 핀 할당은 docs/RDL_코드설계서.md 1.2절과 일치해야 한다.
#pragma once
#include <stdint.h>

// ── 시리얼 ───────────────────────────────────────────────
#define RDL_BAUD            115200UL   // 8N1, 라즈베리파이와 동일
#define RDL_FRAME_MAX       80         // '@' ~ LF 포함 최대 바이트
#define CONTROL_LEASE_MS    1500UL     // Pi 구동 명령의 장치 측 유효 시간

// ── 핀 (아두이노 UNO) ────────────────────────────────────
#define PIN_KEY_R1          5
#define PIN_KEY_R2          4
#define PIN_KEY_R3          3
#define PIN_KEY_R4          2
#define PIN_KEY_C1          6
#define PIN_KEY_C2          7
#define PIN_KEY_C3          8
#define PIN_KEY_C4          9
#define PIN_SERVO           10
#define PIN_LED_G           A0
#define PIN_LED_R           A1
#define PIN_BUZZER          A2
#define PIN_US_TRIG         A4
#define PIN_US_ECHO         A3
#define PIN_REED            A5

// 리드 스위치 극성: 자석이 붙어 문짝이 닫혔을 때 읽히는 값.
// 모듈마다 다르므로 실물 확인 후 LOW/HIGH 중 하나로 맞춘다. (확실하지 않음)
#define REED_CLOSED_LEVEL   LOW
#define REED_DEBOUNCE_MS    30

// ── 서보 ────────────────────────────────────────────────
// Enable only for a bench prototype with the servo disconnected from the installed bolt.
#ifndef RDL_BENCH_SERVO
#define RDL_BENCH_SERVO 0
#endif

#define SERVO_LOCK_DEG      0          // 빗장 돌출 (잠금)
#define SERVO_UNLOCK_DEG    90         // 빗장 들어감 (해제)
#define SERVO_STEP_DEG      3          // 램프 1단계 각도
#define SERVO_STEP_MS       10         // 램프 주기 → 90°에 약 300 ms

// ── 시간 (ms) ───────────────────────────────────────────
#define NO_ENTRY_RELOCK_MS  7000UL
#define CLOSED_RELOCK_MS    2000UL
#define PIN_IDLE_MS         10000UL
#define DOOR_ALERT_MS       3000UL    // 문 열림 경고음 길이
#define AJAR_MS             60000UL    // 문짝 장시간 열림 경고
#define LOCKOUT_MS          30000UL    // 오입력 차단 시간
#define MAX_FAILS           5          // 연속 실패 허용 횟수
#define BENCH_AUTH_LED_MS   500UL
#define BENCH_REED_WAIT_MS  10000UL
#define BENCH_CLOSED_LED_MS 5000UL
#define BENCH_ALARM_ON_MS   1000UL
#define BENCH_ALARM_COUNT   5

// ── 키패드 ──────────────────────────────────────────────
#define PIN_MIN_LEN         4
#define PIN_MAX_LEN         8
// 시제품 초기 PIN. 개인 PIN은 빌드 환경에서 RDL_DEVICE_PIN으로 지정한다.
#define RDL_DEFAULT_PIN     "1234"
#ifndef RDL_DEVICE_PIN
#define RDL_DEVICE_PIN      RDL_DEFAULT_PIN
#endif

// ── 초음파 세션 (cm, ms) ────────────────────────────────
#define US_PERIOD_MS        100        // 측정 주기
#define US_TIMEOUT_US       12000UL    // pulseIn 제한 (약 2 m) — 루프 차단 최소화
#define US_NEAR_CM          50
#define US_FAR_CM           US_NEAR_CM
#define US_ENTER_MS         1000       // 50 cm 이내 유지 시간
#define US_LEAVE_MS         2000       // 50 cm 초과 유지 시간
#define US_INVALID_CM       999

// ── 텔레메트리 ──────────────────────────────────────────
#define TLM_MIN_MS          50         // 변화가 있어도 20 Hz를 넘지 않음
#define TLM_IDLE_MS         500        // 변화가 없으면 2 Hz
