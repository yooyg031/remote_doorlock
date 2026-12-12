#pragma once
#include "config.h"

// Keep the last confirmed range through a short mechanical disturbance.
// Only fresh measurements may advance the visitor detection timers.
class Sonar {
 public:
  void motion(uint32_t now) {
    movedAt_ = now;
    settling_ = true;
    count_ = 0;
    fresh_ = false;
  }

  bool ready(uint32_t now) {
    if (settling_ && now - movedAt_ < 450) return false;
    settling_ = false;
    return true;
  }

  void sample(uint32_t now, int cm) {
    fresh_ = false;
    if (!ready(now)) return;
    if (cm < 2 || cm > (int)(US_TIMEOUT_US / 58UL)) {
      count_ = 0;
      return;
    }
    if (count_ == 3) {
      samples_[0] = samples_[1];
      samples_[1] = samples_[2];
      --count_;
    }
    samples_[count_++] = cm;
    if (count_ < 3) return;
    int low = samples_[0], high = samples_[0];
    for (uint8_t i = 1; i < 3; ++i) {
      if (samples_[i] < low) low = samples_[i];
      if (samples_[i] > high) high = samples_[i];
    }
    const int median = samples_[0] + samples_[1] + samples_[2] - low - high;
    // Two echoes alone must not produce a large step.
    if (last_ != US_INVALID_CM) {
      const int upper = last_ + 15, lower = last_ - 15;
      if ((cm > upper || median > upper) && low <= upper) return;
      if ((cm < lower || median < lower) && high >= lower) return;
    }
    last_ = median;
    confirmedAt_ = now;
    fresh_ = true;
  }

  int distance(uint32_t now) {
    // 300 ms servo travel + 450 ms settling + three 100 ms samples and jitter.
    if (last_ != US_INVALID_CM && now - confirmedAt_ >= 1400) {
      last_ = US_INVALID_CM;
      fresh_ = false;
    }
    return last_;
  }

  bool fresh() const { return fresh_; }

 private:
  uint32_t movedAt_ = 0, confirmedAt_ = 0;
  int samples_[3] = {};
  int last_ = US_INVALID_CM;
  uint8_t count_ = 0;
  bool settling_ = false, fresh_ = false;
};
