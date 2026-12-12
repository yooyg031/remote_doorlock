# firmware/Makefile
#   make test       PC에서 코어 단위시험 (g++)
#   make sim        PC용 SIL 시뮬레이터 빌드 (펌웨어 코어를 그대로 사용)
#   make avr-check  avr-gcc로 UNO용 전체 빌드·메모리 확인 (실제 업로드는 Arduino IDE 또는 arduino-cli)
#                   ARDUINO_CORE, SERVO_LIB, KEYPAD_LIB 경로 필요
CXX      ?= g++
CORE_SRC  = rdl_door/core.cpp rdl_door/proto.cpp

test: build/test_core
	./build/test_core

build/test_core: test/test_core.cpp $(CORE_SRC) rdl_door/*.h
	@mkdir -p build
	$(CXX) -std=c++17 -Wall -Wextra -O1 -o $@ test/test_core.cpp $(CORE_SRC)

sim: build/rdl_sim

build/rdl_sim: sim/rdl_sim.cpp $(CORE_SRC) rdl_door/*.h
	@mkdir -p build
	$(CXX) -std=c++17 -Wall -O2 -o $@ sim/rdl_sim.cpp $(CORE_SRC) -lutil

# ── AVR 빌드 확인 ─────────────────────────────────────────
ARDUINO_CORE ?= /tmp/ard/ArduinoCore-avr
SERVO_LIB    ?= /tmp/ard/Servo
KEYPAD_LIB   ?= /tmp/ard/Keypad
MCU = -mmcu=atmega328p -DF_CPU=16000000L -DARDUINO=10819 -DARDUINO_AVR_UNO -DARDUINO_ARCH_AVR
INC = -I$(ARDUINO_CORE)/libraries/EEPROM/src -I$(ARDUINO_CORE)/cores/arduino -I$(ARDUINO_CORE)/variants/standard -I$(SERVO_LIB)/src -I$(KEYPAD_LIB)/src -Irdl_door
CFLAGS   = $(MCU) $(INC) -Os -w -ffunction-sections -fdata-sections -flto
CXXFLAGS = $(CFLAGS) -std=gnu++11 -fno-exceptions -fno-threadsafe-statics -fpermissive

avr-check:
	@rm -rf build/avr && mkdir -p build/avr
	@printf '#include <Arduino.h>\n#line 1 "rdl_door.ino"\n' > build/avr/sketch.cpp && cat rdl_door/rdl_door.ino >> build/avr/sketch.cpp
	@for f in $(ARDUINO_CORE)/cores/arduino/*.c; do avr-gcc $(CFLAGS) -c $$f -o build/avr/$$(basename $$f).o || exit 1; done
	@for f in $(ARDUINO_CORE)/cores/arduino/*.cpp $(SERVO_LIB)/src/avr/Servo.cpp $(KEYPAD_LIB)/src/*.cpp $(CORE_SRC) build/avr/sketch.cpp; do \
		avr-g++ $(CXXFLAGS) -c $$f -o build/avr/$$(basename $$f).o || exit 1; done
	@for f in $(ARDUINO_CORE)/cores/arduino/*.S; do avr-gcc $(MCU) $(INC) -x assembler-with-cpp -c $$f -o build/avr/$$(basename $$f).o || exit 1; done
	avr-gcc $(MCU) -Os -flto -Wl,--gc-sections -o build/avr/rdl_door.elf build/avr/*.o -lm
	avr-size --mcu=atmega328p -C build/avr/rdl_door.elf

clean:
	rm -rf build

.PHONY: test sim avr-check clean
