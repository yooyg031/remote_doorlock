// RDL 시리얼 프레임: '@' + body + '*' + XOR 체크섬(HEX 2자리) + LF
// body 예) "CMD,012,UNLOCK"  /  "RES,012,UNLOCK,OK,문 열림"
// 이 파일과 proto.cpp는 Arduino API를 쓰지 않으므로 PC(시뮬레이터·단위시험)에서도 그대로 빌드된다.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include "config.h"

uint8_t rdl_checksum(const char* s, size_t n);

// body로 완성 프레임을 out에 만든다. 반환: 길이(LF 포함), 공간 부족이면 0.
size_t rdl_frame(char* out, size_t cap, const char* body);

enum RxResult : uint8_t { RX_NONE = 0, RX_FRAME, RX_BAD_CS, RX_BAD_FMT, RX_OVERFLOW };

struct LineRx {
  char buf[RDL_FRAME_MAX + 1];
  uint8_t len;
  bool overflow;
};

void rdl_rx_init(LineRx& rx);

// 1바이트 입력. RX_FRAME이면 *body에 '@'와 '*' 사이 문자열(NUL 종료)이 담긴다.
RxResult rdl_feed(LineRx& rx, char c, char** body);

// body를 ',' 기준으로 제자리 분할. 반환: 필드 수
uint8_t rdl_split(char* body, char** fields, uint8_t maxf);
