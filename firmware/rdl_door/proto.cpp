#include "proto.h"
#include <string.h>

uint8_t rdl_checksum(const char* s, size_t n) {
  uint8_t c = 0;
  for (size_t i = 0; i < n; i++) c ^= (uint8_t)s[i];
  return c;
}

static char hexd(uint8_t v) { return v < 10 ? (char)('0' + v) : (char)('A' + v - 10); }

static int hexv(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

size_t rdl_frame(char* out, size_t cap, const char* body) {
  size_t n = strlen(body);
  size_t total = n + 5;  // '@' + body + '*' + 2 + '\n'
  if (total > RDL_FRAME_MAX || total + 1 > cap) return 0;
  uint8_t cs = rdl_checksum(body, n);
  out[0] = '@';
  memcpy(out + 1, body, n);
  out[n + 1] = '*';
  out[n + 2] = hexd(cs >> 4);
  out[n + 3] = hexd(cs & 0x0F);
  out[n + 4] = '\n';
  out[n + 5] = '\0';
  return total;
}

void rdl_rx_init(LineRx& rx) { rx.len = 0; rx.overflow = false; }

RxResult rdl_feed(LineRx& rx, char c, char** body) {
  if (c == '\r') return RX_NONE;
  if (c != '\n') {
    if (rx.len >= RDL_FRAME_MAX) { rx.overflow = true; return RX_NONE; }
    rx.buf[rx.len++] = c;
    return RX_NONE;
  }
  // 줄 끝
  uint8_t len = rx.len;
  bool over = rx.overflow;
  rdl_rx_init(rx);
  if (over) return RX_OVERFLOW;
  if (len == 0) return RX_NONE;
  rx.buf[len] = '\0';
  if (rx.buf[0] != '@' || len < 5) return RX_BAD_FMT;
  char* star = (char*)memchr(rx.buf, '*', len);
  if (!star || (size_t)(star - rx.buf) != (size_t)(len - 3)) return RX_BAD_FMT;
  int h = hexv(star[1]), l = hexv(star[2]);
  if (h < 0 || l < 0) return RX_BAD_FMT;
  size_t n = (size_t)(star - rx.buf) - 1;
  if (rdl_checksum(rx.buf + 1, n) != (uint8_t)((h << 4) | l)) return RX_BAD_CS;
  *star = '\0';
  *body = rx.buf + 1;
  return RX_FRAME;
}

uint8_t rdl_split(char* body, char** fields, uint8_t maxf) {
  uint8_t n = 0;
  char* p = body;
  while (n < maxf) {
    fields[n++] = p;
    char* comma = strchr(p, ',');
    if (!comma) break;
    *comma = '\0';
    p = comma + 1;
  }
  return n;
}
