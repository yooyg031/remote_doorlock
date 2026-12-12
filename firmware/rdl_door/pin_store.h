#pragma once
#include <EEPROM.h>
#include <string.h>

// Two alternating records. Publish the marker last so interrupted writes
// leave the previous record usable. Keep the original bench layout at 0.
template<int Base, uint8_t Min, uint8_t Max>
class PinStore {
  struct Record {
    uint8_t marker, generation;
    char digits[Max + 1];
    uint8_t checksum;
  };
  uint8_t slot = 1, generation = 0;

  static uint8_t checksum(const Record& record) {
    uint8_t check = record.generation;
    for (char digit : record.digits) {
      check ^= (uint8_t)digit;
      for (uint8_t bit = 0; bit < 8; ++bit)
        check = (check & 0x80) ? (check << 1) ^ 0x07 : check << 1;
    }
    return check;
  }

  static bool valid(const Record& record) {
    if (record.marker != 0xA7 || record.checksum != checksum(record) || record.digits[Max])
      return false;
    const size_t length = strlen(record.digits);
    if (length < Min || strspn(record.digits, "0123456789") != length) return false;
    for (size_t i = length; i < Max; ++i)
      if (record.digits[i]) return false;
    return true;
  }

 public:
  void load(char* result, const char* initial) {
    Record first, second;
    EEPROM.get(Base, first);
    EEPROM.get(Base + sizeof first, second);
    const bool a = valid(first), b = valid(second);
    if (!a && !b) {
      // Never restore the factory PIN over damaged, committed credentials.
      // An interrupted first write leaves slot zero unpublished.
      const bool fresh = (first.marker == 0xff || first.marker == 0) && second.marker == 0xff;
      strcpy(result, fresh && strlen(initial) <= Max ? initial : "");
      return;
    }
    const uint8_t delta = second.generation - first.generation;
    slot = b && (!a || (delta && delta < 128)) ? 1 : 0;
    const Record& current = slot ? second : first;
    generation = current.generation;
    memcpy(result, current.digits, sizeof current.digits);
  }

  bool save(const char* pin) {
    Record next = {};
    next.generation = generation + 1;
    const size_t length = strlen(pin);
    if (length < Min || length > Max || strspn(pin, "0123456789") != length) return false;
    memcpy(next.digits, pin, length);
    next.checksum = checksum(next);
    const int address = Base + (1 - slot) * sizeof next;
    EEPROM.update(address, 0);
    EEPROM.put(address, next);
    next.marker = 0xA7;
    EEPROM.update(address, next.marker);
    Record stored;
    EEPROM.get(address, stored);
    if (memcmp(&stored, &next, sizeof next)) return false;
    slot = 1 - slot;
    generation = next.generation;
    return true;
  }
};
