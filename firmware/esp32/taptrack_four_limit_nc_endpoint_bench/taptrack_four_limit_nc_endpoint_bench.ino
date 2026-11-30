// TapTrack ESP32-S3 — FOUR-LIMIT NC ENDPOINT BENCH CANDIDATE.
// Bench commissioning only: both motors must be detached from the shutter.
// NC inputs: S1 OPEN=15, S1 CLOSE=47, S2 OPEN=17, S2 CLOSE=21, E-stop=12.
// Existing source-backed PUL/DIR assignments are retained: S1=4/5, S2=6/7.
// No ENABLE/ENA GPIO is defined by the available source; do not infer one.
// Protocol remains RC3 V2 (HELLO/READY, STATUS/STATE, CMD/RSP).
// An NC open cannot distinguish an intentional endpoint from a broken wire.
// TARGET_LIMIT_OPEN reports an unknown position only in this unloaded bench
// mode. It is not proof of cabinet travel and is not production homing logic.
// A GPIO stop is not an independent hardware emergency stop. Keep the 24V
// driver supply isolated except for a supervised unloaded bench test, and keep
// an independent hardware cutoff in circuit. Never operate a loaded shutter.
// Power down before making or changing any electrical connection.

#include <Arduino.h>
#if !defined(ARDUINO_USB_CDC_ON_BOOT) || ARDUINO_USB_CDC_ON_BOOT != 1 || !defined(ARDUINO_USB_MODE) || ARDUINO_USB_MODE != 1
#error "Select USB CDC On Boot: Enabled and USB Mode: Hardware CDC and JTAG"
#endif
#include <esp_system.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define STEP1 4
#define DIR1  5
#define STEP2 6
#define DIR2  7

// Each NC sensing input connects only to its confirmed GPIO and ESP32 GND.
// Keep the isolated low-voltage STOP_BUTTON contact separate from mains E-stop.
#define S1_OPEN_LIMIT   15
#define S1_CLOSE_LIMIT  47
#define S2_OPEN_LIMIT   17
#define S2_CLOSE_LIMIT  21
#define STOP_BUTTON     12

static const uint8_t PROTOCOL_VERSION = 2;
static const size_t MAX_FRAME_BYTES = 96;
static const uint32_t CONSERVATIVE_HALF_PERIOD_US = 1000;
static const uint32_t MEDIUM_HALF_PERIOD_US = 750;
static const uint32_t FAST_HALF_PERIOD_US = 500;
static const uint32_t RAMP_PULSES = 200;
static const uint32_t DIR_SETUP_US = 5;
static const uint32_t PARTIAL_FRAME_TIMEOUT_MS = 250;
static const uint32_t POST_MOTION_DRAIN_MS = 100;
static const uint32_t ENDPOINT_STABLE_MS = 20;
static const uint32_t ENDPOINT_QUALIFY_TIMEOUT_MS = 300;
static const uint32_t ENDPOINT_RELEASE_STABLE_MS = 20;
static const uint32_t MAX_MOTION_DURATION_MS = 10000;
static const uint32_t MAX_TRAVEL_STEPS = 10000;
static const uint32_t COMMUNICATION_WATCHDOG_MS = 750;

// NC switch to GND, pinMode(INPUT_PULLUP):
// LOW  = contact is closed (normal), HIGH = pressed or broken/open circuit.
static bool contactOpen(uint8_t pin) {
  return digitalRead(pin) == HIGH;
}

static uint8_t targetLimitPin(char command) {
  switch (command) {
    case '1': return S1_OPEN_LIMIT;
    case '2': return S1_CLOSE_LIMIT;
    case '3': return S2_OPEN_LIMIT;
    case '4': return S2_CLOSE_LIMIT;
    default: return STOP_BUTTON;
  }
}

static uint8_t stationForCommand(char command) {
  return (command == '1' || command == '2') ? 1 : 2;
}

static char reverseCommand(char command) {
  switch (command) {
    case '1': return '2';
    case '2': return '1';
    case '3': return '4';
    case '4': return '3';
    default: return 0;
  }
}

static uint8_t commandInputIndex(char command) {
  switch (command) {
    case '1': return 0;
    case '2': return 1;
    case '3': return 2;
    case '4': return 3;
    default: return 0;
  }
}

static uint8_t readLimitMask() {
  return static_cast<uint8_t>((contactOpen(S1_OPEN_LIMIT) ? 1 : 0) |
                              (contactOpen(S1_CLOSE_LIMIT) ? 2 : 0) |
                              (contactOpen(S2_OPEN_LIMIT) ? 4 : 0) |
                              (contactOpen(S2_CLOSE_LIMIT) ? 8 : 0));
}

static bool maskHasConflict(uint8_t mask) {
  return ((mask & 0x03) == 0x03) || ((mask & 0x0C) == 0x0C);
}

enum class MotorState : uint8_t {
  IDLE,
  MOVING,
  QUALIFYING_ENDPOINT,
  DRAINING,
};

MotorState motorState = MotorState::IDLE;
char sessionId[17] = {0};
bool handshakeComplete = false;
uint32_t lastTransactionId = 0;
char lastTransactionCommand = 0;

char frameBuffer[MAX_FRAME_BYTES] = {0};
size_t frameLength = 0;
bool discardingFrame = false;
bool frameStartedBusy = false;
const char *discardReason = "BAD_FRAME";
uint32_t lastFrameByteMs = 0;

uint8_t activeStepPin = STEP1;
uint8_t activeDirectionPin = DIR1;
char activeCommand = 0;
uint32_t activeTransactionId = 0;
uint32_t pulsesIssued = 0;
uint32_t nextStepAtUs = 0;
uint32_t motionStartedAtMs = 0;
uint32_t lastMotionInputMs = 0;
uint32_t lastHostActivityMs = 0;
bool stepIsHigh = false;
uint32_t selectedHalfPeriodUs = CONSERVATIVE_HALF_PERIOD_US;
const char *selectedProfile = "conservative";

uint8_t inputMaskAtStart = 0;
char endpointStopCommand[2] = {0, 0};
uint32_t endpointReleasedSinceMs[2] = {0, 0};
uint32_t endpointCandidateStartedMs = 0;
uint32_t endpointRawOpenSinceMs = 0;
bool endpointRawWasOpen = false;
bool limitAbortLatched = false;

// Safety latches are cleared only by a fresh ESP32 boot plus the RC3 recovery
// handshake; releasing an input never resumes movement or clears a fault.
bool stopLatched = false;
const char *motionFinalStatus = "DONE";
const char *motionFinalReason = nullptr;

bool isLowerHex(const char *value, size_t expectedLength) {
  if (strlen(value) != expectedLength) return false;
  for (size_t index = 0; index < expectedLength; ++index) {
    const char character = value[index];
    if (!((character >= '0' && character <= '9') ||
          (character >= 'a' && character <= 'f'))) {
      return false;
    }
  }
  return true;
}

void sendError(const char *reason) {
  Serial.print("ERR,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(reason);
  Serial.write('\n');
}

void sendResponse(uint32_t transactionId, const char *status, char command,
                  const char *reason = nullptr) {
  Serial.print("RSP,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(transactionId);
  Serial.print(',');
  Serial.print(status);
  Serial.print(',');
  Serial.print(command);
  if (reason != nullptr) {
    Serial.print(',');
    Serial.print(reason);
  }
  Serial.write('\n');
}

bool parseTransactionId(const char *value, uint32_t &transactionId) {
  const size_t length = strlen(value);
  if (length == 0 || length > 10 || (value[0] == '0' && length > 1)) return false;
  uint32_t parsed = 0;
  for (size_t index = 0; value[index] != '\0'; ++index) {
    if (value[index] < '0' || value[index] > '9') return false;
    const uint32_t digit = static_cast<uint8_t>(value[index] - '0');
    if (parsed > (UINT32_MAX - digit) / 10) return false;
    parsed = parsed * 10 + digit;
  }
  if (parsed == 0) return false;
  transactionId = parsed;
  return true;
}

size_t splitFields(char *line, char *fields[], size_t maxFields) {
  size_t count = 0;
  char *fieldStart = line;
  for (char *cursor = line;; ++cursor) {
    if (*cursor == ',' || *cursor == '\0') {
      if (count >= maxFields || cursor == fieldStart) return 0;
      fields[count++] = fieldStart;
      if (*cursor == '\0') break;
      *cursor = '\0';
      fieldStart = cursor + 1;
    }
  }
  return count;
}

void rejectCommand(uint32_t transactionId, char command, const char *reason) {
  sendResponse(transactionId, "REJECTED", command, reason);
}

// Stop issuing pulses and finish a currently active transaction without claiming
// successful travel for an E-stop or sensor fault. This is NOT a hardware E-stop.
void haltMotion(const char *status, const char *reason) {
  digitalWrite(activeStepPin, LOW);
  stepIsHigh = false;
  pulsesIssued = 0;
  motionFinalStatus = status;
  motionFinalReason = reason;
  if (motorState == MotorState::MOVING) {
    motorState = MotorState::DRAINING;
    lastMotionInputMs = millis();
  }
}

void latchUnexpectedLimit() {
  limitAbortLatched = true;
  digitalWrite(activeStepPin, LOW);
  stepIsHigh = false;
  pulsesIssued = 0;
  if (motorState != MotorState::IDLE) {
    const bool beginDrain = motorState != MotorState::DRAINING ||
                            motionFinalReason == nullptr ||
                            strcmp(motionFinalReason, "LIMIT_INPUT_OPEN") != 0;
    motionFinalStatus = "ABORTED";
    motionFinalReason = "LIMIT_INPUT_OPEN";
    motorState = MotorState::DRAINING;
    if (beginDrain) lastMotionInputMs = millis();
  }
}

void latchMotionFault(const char *reason) {
  limitAbortLatched = true;
  digitalWrite(activeStepPin, LOW);
  stepIsHigh = false;
  pulsesIssued = 0;
  motionFinalStatus = "ABORTED";
  motionFinalReason = reason;
  motorState = MotorState::DRAINING;
  lastMotionInputMs = millis();
}

uint32_t currentHalfPeriodUs() {
  const uint32_t target = selectedHalfPeriodUs;
  if (pulsesIssued < RAMP_PULSES) {
    const uint32_t remainingRamp = RAMP_PULSES - pulsesIssued;
    return target + ((CONSERVATIVE_HALF_PERIOD_US - target) * remainingRamp) / RAMP_PULSES;
  }
  if (pulsesIssued >= MAX_TRAVEL_STEPS - RAMP_PULSES) {
    const uint32_t remainingBeforeLimit = MAX_TRAVEL_STEPS - pulsesIssued;
    if (remainingBeforeLimit < RAMP_PULSES) {
      return target + ((CONSERVATIVE_HALF_PERIOD_US - target) * remainingBeforeLimit) / RAMP_PULSES;
    }
  }
  return target;
}

bool unexpectedNewInput(uint8_t mask) {
  const uint8_t targetIndex = commandInputIndex(activeCommand);
  for (uint8_t index = 0; index < 4; ++index) {
    const uint8_t bit = static_cast<uint8_t>(1U << index);
    if (index != targetIndex && (mask & bit) != 0 && (inputMaskAtStart & bit) == 0) {
      return true;
    }
  }
  return false;
}

void serviceSafetyInputs() {
  if (contactOpen(STOP_BUTTON)) {
    stopLatched = true;
  }
  if (stopLatched) {
    if (motorState != MotorState::IDLE) {
      const bool beginDrain = motorState != MotorState::DRAINING ||
                              motionFinalReason == nullptr ||
                              strcmp(motionFinalReason, "STOP_LATCHED") != 0;
      digitalWrite(activeStepPin, LOW);
      stepIsHigh = false;
      pulsesIssued = 0;
      motionFinalStatus = "ABORTED";
      motionFinalReason = "STOP_LATCHED";
      motorState = MotorState::DRAINING;
      if (beginDrain) lastMotionInputMs = millis();
    }
    return;
  }

  const uint32_t now = millis();
  const uint8_t mask = readLimitMask();
  if (maskHasConflict(mask)) {
    latchUnexpectedLimit();
    return;
  }

  if (motorState == MotorState::IDLE) {
    for (uint8_t stationIndex = 0; stationIndex < 2; ++stationIndex) {
      const char endpoint = endpointStopCommand[stationIndex];
      if (endpoint == 0) continue;
      if (contactOpen(targetLimitPin(endpoint))) {
        endpointReleasedSinceMs[stationIndex] = 0;
      } else if (endpointReleasedSinceMs[stationIndex] == 0) {
        endpointReleasedSinceMs[stationIndex] = now;
      }
    }
    return;
  }

  if (motorState != MotorState::MOVING && motorState != MotorState::QUALIFYING_ENDPOINT) {
    return;
  }
  if (motorState == MotorState::MOVING &&
      static_cast<uint32_t>(now - motionStartedAtMs) >= MAX_MOTION_DURATION_MS) {
    latchMotionFault("MOTION_TIMEOUT");
    return;
  }
  if (motorState == MotorState::MOVING && pulsesIssued >= MAX_TRAVEL_STEPS) {
    latchMotionFault("TRAVEL_LIMIT_REACHED");
    return;
  }
  if ((motorState == MotorState::MOVING || motorState == MotorState::QUALIFYING_ENDPOINT) &&
      static_cast<uint32_t>(now - lastHostActivityMs) >= COMMUNICATION_WATCHDOG_MS) {
    latchMotionFault("COMMUNICATION_LOST");
    return;
  }
  if (unexpectedNewInput(mask)) {
    latchUnexpectedLimit();
    return;
  }

  const bool targetOpen = contactOpen(targetLimitPin(activeCommand));
  if (motorState == MotorState::MOVING) {
    if (targetOpen) {
      // Remove STEP immediately. The 20 ms qualification is after the stop and
      // only decides whether this bench endpoint is stable enough to report.
      digitalWrite(activeStepPin, LOW);
      stepIsHigh = false;
      pulsesIssued = 0;
      motorState = MotorState::QUALIFYING_ENDPOINT;
      endpointCandidateStartedMs = now;
      endpointRawOpenSinceMs = now;
      endpointRawWasOpen = true;
    }
    return;
  }

  if (targetOpen) {
    if (!endpointRawWasOpen) {
      endpointRawWasOpen = true;
      endpointRawOpenSinceMs = now;
    }
    if (static_cast<uint32_t>(now - endpointRawOpenSinceMs) >= ENDPOINT_STABLE_MS) {
      const uint8_t stationIndex = static_cast<uint8_t>(stationForCommand(activeCommand) - 1);
      endpointStopCommand[stationIndex] = activeCommand;
      endpointReleasedSinceMs[stationIndex] = 0;
      motionFinalStatus = "ABORTED";
      motionFinalReason = "TARGET_LIMIT_OPEN";
      motorState = MotorState::DRAINING;
      lastMotionInputMs = now;
    }
  } else {
    endpointRawWasOpen = false;
    if (static_cast<uint32_t>(now - endpointCandidateStartedMs) >= ENDPOINT_QUALIFY_TIMEOUT_MS) {
      // The stop is retained; an unqualified opening is a fail-closed fault.
      latchUnexpectedLimit();
    }
  }
}

void beginMovement(uint32_t transactionId, char command) {
  serviceSafetyInputs();
  if (stopLatched) {
    rejectCommand(transactionId, command, "STOP_LATCHED");
    return;
  }
  if (limitAbortLatched) {
    rejectCommand(transactionId, command, "STOP_LATCHED");
    return;
  }
  const uint8_t stationIndex = static_cast<uint8_t>(stationForCommand(command) - 1);
  if (endpointStopCommand[stationIndex] != 0) {
    if (command != reverseCommand(endpointStopCommand[stationIndex])) {
      rejectCommand(transactionId, command, "ENDPOINT_REVERSE_REQUIRED");
      return;
    }
    const uint32_t releasedSince = endpointReleasedSinceMs[stationIndex];
    if (contactOpen(targetLimitPin(endpointStopCommand[stationIndex])) || releasedSince == 0 ||
        static_cast<uint32_t>(millis() - releasedSince) < ENDPOINT_RELEASE_STABLE_MS) {
      rejectCommand(transactionId, command, "ENDPOINT_REVERSE_REQUIRED");
      return;
    }
  }
  const uint8_t currentMask = readLimitMask();
  if (maskHasConflict(currentMask)) {
    limitAbortLatched = true;
    rejectCommand(transactionId, command, "TARGET_LIMIT_ACTIVE");
    return;
  }
  if (contactOpen(targetLimitPin(command))) {
    rejectCommand(transactionId, command, "TARGET_LIMIT_ACTIVE");
    return;
  }

  activeTransactionId = transactionId;
  activeCommand = command;
  motionStartedAtMs = millis();
  inputMaskAtStart = currentMask;
  endpointCandidateStartedMs = 0;
  endpointRawOpenSinceMs = 0;
  endpointRawWasOpen = false;
  pulsesIssued = 0;
  stepIsHigh = false;
  lastHostActivityMs = millis();
  motionFinalStatus = "DONE";
  motionFinalReason = nullptr;

  switch (command) {
    case '1': activeStepPin = STEP1; activeDirectionPin = DIR1; digitalWrite(DIR1, HIGH); break;
    case '2': activeStepPin = STEP1; activeDirectionPin = DIR1; digitalWrite(DIR1, LOW); break;
    case '3': activeStepPin = STEP2; activeDirectionPin = DIR2; digitalWrite(DIR2, HIGH); break;
    case '4': activeStepPin = STEP2; activeDirectionPin = DIR2; digitalWrite(DIR2, LOW); break;
    default: return;
  }
  delayMicroseconds(DIR_SETUP_US);
  endpointStopCommand[stationIndex] = 0;
  endpointReleasedSinceMs[stationIndex] = 0;

  motorState = MotorState::MOVING;
  nextStepAtUs = micros() + 10000;
  sendResponse(transactionId, "ACCEPTED", command);
  sendResponse(transactionId, "BUSY", command);
}

void processHello(char *fields[], size_t count) {
  if (count != 3 || strcmp(fields[0], "HELLO") != 0) {
    sendError("BAD_FRAME");
    return;
  }
  if (strcmp(fields[1], "2") != 0) {
    sendError("BAD_VERSION");
    return;
  }
  if (!isLowerHex(fields[2], 16)) {
    sendError("BAD_NONCE");
    return;
  }
  const char *stateName = motorState == MotorState::IDLE
                              ? "IDLE"
                              : motorState == MotorState::MOVING ? "MOVING" : "DRAINING";
  Serial.print("READY,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(fields[2]);
  Serial.print(',');
  Serial.print(lastTransactionId);
  Serial.print(',');
  Serial.print(stateName);
  Serial.write('\n');
  handshakeComplete = true;
}

// Read-only V2 safety status. Does not arm, clear the stop latch,
// advance the transaction counter, or generate movement pulses.
void processStatus(char *fields[], size_t count) {
  if (!handshakeComplete) {
    sendError("HELLO_REQUIRED");
    return;
  }
  if (count != 3 || strcmp(fields[0], "STATUS") != 0) {
    sendError("BAD_FRAME");
    return;
  }
  if (strcmp(fields[1], "2") != 0) {
    sendError("BAD_VERSION");
    return;
  }
  if (!isLowerHex(fields[2], 16)) {
    sendError("BAD_NONCE");
    return;
  }

  serviceSafetyInputs();
  const bool limit1Open = contactOpen(S1_OPEN_LIMIT);
  const bool limit2Open = contactOpen(S2_OPEN_LIMIT);
  const bool limit1Close = contactOpen(S1_CLOSE_LIMIT);
  const bool limit2Close = contactOpen(S2_CLOSE_LIMIT);
  const char *stateName = motorState == MotorState::IDLE
                              ? "IDLE"
                              : motorState == MotorState::MOVING ? "MOVING" : "DRAINING";
  Serial.print("STATE,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(fields[2]);
  Serial.print(',');
  Serial.print(lastTransactionId);
  Serial.print(',');
  Serial.print(stateName);
  Serial.print(',');
  Serial.print(stopLatched ? '1' : '0');
  Serial.print(',');
  Serial.print(limit1Open ? '1' : '0');
  Serial.print(',');
  Serial.print(limit2Open ? '1' : '0');
  Serial.print(',');
  Serial.print(limit1Close ? '1' : '0');
  Serial.print(',');
  Serial.print(limit2Close ? '1' : '0');
  Serial.print(',');
  Serial.print(limitAbortLatched ? '1' : '0');
  Serial.print(",BENCH_NC_ENDPOINT");
  Serial.write('\n');
}

void processCommand(char *fields[], size_t count, bool startedBusy) {
  if (!handshakeComplete) {
    sendError("HELLO_REQUIRED");
    return;
  }
  if (count != 5 || strcmp(fields[0], "CMD") != 0) {
    sendError("BAD_FRAME");
    return;
  }
  if (strcmp(fields[1], "2") != 0) {
    sendError("BAD_VERSION");
    return;
  }

  uint32_t transactionId = 0;
  if (!parseTransactionId(fields[3], transactionId)) {
    sendError("BAD_TRANSACTION");
    return;
  }
  if (fields[4][0] == '\0' || fields[4][1] != '\0' ||
      (fields[4][0] < '1' || fields[4][0] > '4')) {
    rejectCommand(transactionId, fields[4][0], "BAD_COMMAND");
    return;
  }
  const char command = fields[4][0];
  if (strcmp(fields[2], sessionId) != 0) {
    rejectCommand(transactionId, command, "STALE_SESSION");
    return;
  }

  if (transactionId <= lastTransactionId) {
    rejectCommand(transactionId, command,
                  transactionId == lastTransactionId && command == lastTransactionCommand
                      ? "DUPLICATE_TRANSACTION"
                      : "STALE_TRANSACTION");
    return;
  }

  lastTransactionId = transactionId;
  lastTransactionCommand = command;
  if (startedBusy || motorState != MotorState::IDLE) {
    rejectCommand(transactionId, command, "BUSY");
    return;
  }
  beginMovement(transactionId, command);
}

void processPing(char *fields[], size_t count) {
  if (!handshakeComplete) {
    sendError("HELLO_REQUIRED");
    return;
  }
  if (count != 3 || strcmp(fields[0], "PING") != 0 || strcmp(fields[1], "2") != 0 ||
      !isLowerHex(fields[2], 16)) {
    sendError("BAD_FRAME");
    return;
  }
  lastHostActivityMs = millis();
  Serial.print("PONG,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(fields[2]);
  Serial.write('\n');
}

void processSpeed(char *fields[], size_t count) {
  if (!handshakeComplete) {
    sendError("HELLO_REQUIRED");
    return;
  }
  if (count != 4 || strcmp(fields[0], "SPEED") != 0 || strcmp(fields[1], "2") != 0) {
    sendError("BAD_FRAME");
    return;
  }
  if (strcmp(fields[2], sessionId) != 0) {
    sendError("STALE_SESSION");
    return;
  }
  if (motorState != MotorState::IDLE) {
    sendError("BUSY");
    return;
  }
  if (strcmp(fields[3], "conservative") == 0) {
    selectedHalfPeriodUs = CONSERVATIVE_HALF_PERIOD_US;
    selectedProfile = "conservative";
  } else if (strcmp(fields[3], "medium") == 0) {
    selectedHalfPeriodUs = MEDIUM_HALF_PERIOD_US;
    selectedProfile = "medium";
  } else if (strcmp(fields[3], "fast") == 0) {
    selectedHalfPeriodUs = FAST_HALF_PERIOD_US;
    selectedProfile = "fast";
  } else {
    sendError("BAD_PROFILE");
    return;
  }
  Serial.print("SPEED_ACK,2,");
  Serial.print(sessionId);
  Serial.print(',');
  Serial.print(selectedProfile);
  Serial.write('\n');
}

void processFrame(bool startedBusy) {
  frameBuffer[frameLength] = '\0';
  char *fields[6] = {nullptr};
  const size_t count = splitFields(frameBuffer, fields, 6);
  if (count == 0) {
    sendError(discardReason);
    return;
  }
  if (strcmp(fields[0], "HELLO") == 0) {
    processHello(fields, count);
  } else if (strcmp(fields[0], "STATUS") == 0) {
    processStatus(fields, count);
  } else if (strcmp(fields[0], "PING") == 0) {
    processPing(fields, count);
  } else if (strcmp(fields[0], "SPEED") == 0) {
    processSpeed(fields, count);
  } else if (strcmp(fields[0], "CMD") == 0) {
    processCommand(fields, count, startedBusy);
  } else {
    sendError("UNEXPECTED_FRAME");
  }
}

void resetFrame() {
  frameLength = 0;
  discardingFrame = false;
  frameStartedBusy = false;
  discardReason = "BAD_FRAME";
}

void serviceSerialInput() {
  while (Serial.available() > 0) {
    // Check the STOP input even while processing incoming USB data.
    serviceSafetyInputs();
    const int incoming = Serial.read();
    if (incoming < 0) return;
    const char value = static_cast<char>(incoming);
    lastFrameByteMs = millis();
    lastMotionInputMs = lastFrameByteMs;
    lastHostActivityMs = lastFrameByteMs;

    if (frameLength == 0 && !discardingFrame) {
      frameStartedBusy = motorState != MotorState::IDLE;
    }
    if (value == '\n') {
      if (discardingFrame) {
        sendError(discardReason);
      } else if (frameLength == 0) {
        sendError("EMPTY_FRAME");
      } else {
        processFrame(frameStartedBusy);
      }
      resetFrame();
      continue;
    }
    if (value == '\r' || value == '\0' || value < 0x20 || value > 0x7e) {
      discardingFrame = true;
      discardReason = "BAD_FRAME";
      frameLength = 0;
      continue;
    }
    if (discardingFrame) continue;
    if (frameLength >= MAX_FRAME_BYTES - 1) {
      discardingFrame = true;
      discardReason = "FRAME_TOO_LONG";
      frameLength = 0;
      continue;
    }
    frameBuffer[frameLength++] = value;
  }
}

void expirePartialFrame() {
  if ((frameLength > 0 || discardingFrame) &&
      static_cast<uint32_t>(millis() - lastFrameByteMs) > PARTIAL_FRAME_TIMEOUT_MS) {
    discardingFrame = true;
    frameLength = 0;
    discardReason = "PARTIAL_FRAME";
  }
}

void serviceMotor() {
  serviceSafetyInputs();  // check before every potential step edge
  if (motorState == MotorState::MOVING) {
    const uint32_t now = micros();
    if (static_cast<int32_t>(now - nextStepAtUs) < 0) return;

    if (!stepIsHigh) {
      digitalWrite(activeStepPin, HIGH);
      stepIsHigh = true;
      nextStepAtUs = now + currentHalfPeriodUs();
      return;
    }

    digitalWrite(activeStepPin, LOW);
    stepIsHigh = false;
    ++pulsesIssued;
    nextStepAtUs = now + currentHalfPeriodUs();
    return;
  }

  if (motorState == MotorState::DRAINING && frameLength == 0 && !discardingFrame &&
      Serial.available() == 0 &&
      static_cast<uint32_t>(millis() - lastMotionInputMs) >= POST_MOTION_DRAIN_MS) {
    sendResponse(activeTransactionId, motionFinalStatus, activeCommand, motionFinalReason);
    activeTransactionId = 0;
    activeCommand = 0;
    motorState = MotorState::IDLE;
  }
}

void setup() {
  // Step outputs retain their prior assignments. Driver outputs may float while
  // the ESP32 starts; external safe wiring/driver control is still necessary.
  digitalWrite(STEP1, LOW);
  digitalWrite(DIR1, LOW);
  digitalWrite(STEP2, LOW);
  digitalWrite(DIR2, LOW);
  pinMode(STEP1, OUTPUT);
  pinMode(DIR1, OUTPUT);
  pinMode(STEP2, OUTPUT);
  pinMode(DIR2, OUTPUT);
  digitalWrite(STEP1, LOW);
  digitalWrite(DIR1, LOW);
  digitalWrite(STEP2, LOW);
  digitalWrite(DIR2, LOW);

  pinMode(S1_OPEN_LIMIT, INPUT_PULLUP);
  pinMode(S1_CLOSE_LIMIT, INPUT_PULLUP);
  pinMode(S2_OPEN_LIMIT, INPUT_PULLUP);
  pinMode(S2_CLOSE_LIMIT, INPUT_PULLUP);
  pinMode(STOP_BUTTON, INPUT_PULLUP);
  stopLatched = contactOpen(STOP_BUTTON);

  const uint64_t randomSession = (static_cast<uint64_t>(esp_random()) << 32) | esp_random();
  snprintf(sessionId, sizeof(sessionId), "%016llx", static_cast<unsigned long long>(randomSession));

  Serial.begin(115200);
  resetFrame();
  lastFrameByteMs = millis();
  lastMotionInputMs = millis();
  lastHostActivityMs = millis();
}

void loop() {
  serviceSafetyInputs();
  serviceSerialInput();
  expirePartialFrame();
  serviceMotor();
  // Yield only while idle, as in the working USB diagnostic.
  // No added delay during step generation or post-motion drain.
  if (motorState == MotorState::IDLE) {
    delay(1);
  }
}
