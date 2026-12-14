#pragma once
// Deliberately unconfigured: these are commissioning records, not guessed defaults.
// A qualified hardware owner must supply verified values before an actuation build.
#define TAPTRACK_VERIFIED_RELAY_CONFIGURATION 0
#define TAPTRACK_RELAY_ACTIVE_LEVEL -1
#define TAPTRACK_OPEN_CHANNEL -1
#define TAPTRACK_HEARTBEAT_MS 0u
#define TAPTRACK_TRAVEL_MS 0u
#define TAPTRACK_REVERSAL_DEADTIME_MS 0u
#if TAPTRACK_VERIFIED_RELAY_CONFIGURATION
static_assert(TAPTRACK_RELAY_ACTIVE_LEVEL == 0 || TAPTRACK_RELAY_ACTIVE_LEVEL == 1, "Verified polarity required");
static_assert(TAPTRACK_OPEN_CHANNEL == 1 || TAPTRACK_OPEN_CHANNEL == 2, "Verified direction required");
static_assert(TAPTRACK_HEARTBEAT_MS > 250 && TAPTRACK_HEARTBEAT_MS <= 1000, "Heartbeat bound required");
static_assert(TAPTRACK_TRAVEL_MS > 0 && TAPTRACK_TRAVEL_MS < 0x80000000u, "Verified travel bound required");
static_assert(TAPTRACK_REVERSAL_DEADTIME_MS > 0 && TAPTRACK_REVERSAL_DEADTIME_MS < 0x80000000u, "Verified deadtime required");
#endif
