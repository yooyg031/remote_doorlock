// Arduino Uno 4x4 keypad wiring test for remote_doorlock.
// Connector order: R4 R3 R2 R1 C1 C2 C3 C4 -> D2 through D9.
// Open Serial Monitor at 115200 baud. Press and release one key at a time.

#include <Arduino.h>

const uint8_t rowPins[] = {5, 4, 3, 2};  // R1, R2, R3, R4
const uint8_t colPins[] = {6, 7, 8, 9};  // C1, C2, C3, C4
const char keyOrder[] = "123A456B789C*0#D";
const uint8_t keyCount = sizeof(keyOrder) - 1;
const unsigned long debounceMs = 30;
const int8_t noKey = -1;
const int8_t multipleKeys = -2;

int8_t candidateKey = noKey;
int8_t stableKey = noKey;
unsigned long candidateSince = 0;
uint8_t nextKey = 0;
bool readyForPress = true;

int8_t scanKey() {
  int8_t detectedKey = noKey;
  for (uint8_t col = 0; col < 4; ++col) {
    // Drive only the active column low. Other columns stay high impedance.
    digitalWrite(colPins[col], LOW);
    pinMode(colPins[col], OUTPUT);
    delayMicroseconds(5);
    for (uint8_t row = 0; row < 4; ++row) {
      if (digitalRead(rowPins[row]) == LOW) {
        detectedKey = (detectedKey == noKey) ? row * 4 + col : multipleKeys;
      }
    }
    pinMode(colPins[col], INPUT);
  }
  return detectedKey;
}

void printPrompt() {
  Serial.print(F("Press "));
  Serial.print(keyOrder[nextKey]);
  Serial.print(F(" ("));
  Serial.print(nextKey + 1);
  Serial.println(F("/16), then release."));
}

void setup() {
  for (uint8_t pin : rowPins) {
    pinMode(pin, INPUT_PULLUP);
  }
  for (uint8_t pin : colPins) {
    pinMode(pin, INPUT);
  }
  Serial.begin(115200);
  Serial.println(F("RDL keypad test. Press one key at a time."));
  printPrompt();
}

void loop() {
  const int8_t sampledKey = scanKey();
  const unsigned long now = millis();
  if (sampledKey != candidateKey) {
    candidateKey = sampledKey;
    candidateSince = now;
    return;
  }
  if (candidateKey == stableKey || now - candidateSince < debounceMs) {
    return;
  }

  stableKey = candidateKey;
  if (stableKey == noKey) {
    readyForPress = true;
    return;
  }
  if (!readyForPress) {
    return;
  }
  readyForPress = false;
  if (stableKey == multipleKeys) {
    Serial.println(F("Multiple contacts detected. Release and try one key."));
    return;
  }

  const uint8_t row = stableKey / 4;
  const uint8_t col = stableKey % 4;
  Serial.print(F("Detected "));
  Serial.print(keyOrder[stableKey]);
  Serial.print(F(" | R"));
  Serial.print(row + 1);
  Serial.print(F("=D"));
  Serial.print(rowPins[row]);
  Serial.print(F(", C"));
  Serial.print(col + 1);
  Serial.print(F("=D"));
  Serial.println(colPins[col]);

  if (nextKey == keyCount) {
    return;
  }
  if (stableKey != nextKey) {
    Serial.println(F("Mismatch. Check the row/column wiring or retry."));
    printPrompt();
    return;
  }

  ++nextKey;
  if (nextKey == keyCount) {
    Serial.println(F("PASS: all 16 keys matched. Reset to run again."));
    return;
  }
  printPrompt();
}
