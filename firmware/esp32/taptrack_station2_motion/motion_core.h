#pragma once
#include <stdint.h>

// Portable motion state machine. No GPIO, no hardware enable or recovery bypass.
namespace taptrack {
enum class Direction { stopped, opening, closing };
enum class Result { accepted, busy, bad_command, bad_transaction, inhibited,
                    stop_latched, limit_open, communication_lost, timeout,
                    driver_fault, no_event };
struct Inputs {
    bool upper_open;
    bool lower_open;
    bool stop_open;
};
// A future verified driver must enforce break-before-make independently of this
// class, use a hardware cutoff, and return false if it cannot enable safely.
struct Driver {
    virtual ~Driver() = default;
    virtual bool ready() const = 0;
    virtual bool start(Direction direction) = 0;
    virtual void stop() = 0;
};
class MotionCore {
    Driver& driver;
    uint32_t heartbeat_ms;
    uint32_t travel_ms;
    uint32_t last_ping = 0, began = 0, last_txn = 0;
    Direction direction = Direction::stopped;
    Result fault = Result::no_event;
    bool configured = false;
    bool authorized = false;
    bool greeted = false;
    Result trip(Result reason) {
        driver.stop();
        direction = Direction::stopped;
        authorized = false;
        fault = reason;
        return reason;
    }
public:
    // Limits are explicit configuration, not guesses about this cabinet.
    MotionCore(Driver& d, uint32_t heartbeat, uint32_t travel,
               bool commissioning_verified)
        : driver(d), heartbeat_ms(heartbeat), travel_ms(travel) {
        driver.stop();
        configured = commissioning_verified && heartbeat > 0 &&
            heartbeat < 0x80000000u && travel > 0 && travel < 0x80000000u;
        authorized = false;
    }
    Direction motion() const { return direction; }
    Result latched_fault() const { return fault; }
    uint32_t transaction() const { return last_txn; }
    void hello() {
        if (direction != Direction::stopped) trip(Result::communication_lost);
        authorized = false;
        greeted = true;
    }
    bool arm(Inputs in, uint32_t now) {
        update(in, now);
        if (!configured || !greeted || !driver.ready() || authorized ||
            direction != Direction::stopped || last_txn != 0 ||
            fault != Result::no_event || in.upper_open || in.lower_open || in.stop_open) return false;
        authorized = true;
        return true;
    }
    void disarm() {
        if (direction != Direction::stopped) trip(Result::communication_lost);
        authorized = false;
        driver.stop();
    }
    Result ping(uint32_t now) {
        if (!greeted || fault != Result::no_event) return Result::no_event;
        if (direction != Direction::stopped && uint32_t(now-last_ping) >= heartbeat_ms)
            return trip(Result::communication_lost);
        last_ping = now;
        return Result::no_event;
    }
    Result update(Inputs in, uint32_t now) {
        if (fault != Result::no_event) return Result::no_event;
        if (in.stop_open) return trip(Result::stop_latched);
        if (in.upper_open && in.lower_open) return trip(Result::limit_open);
        if (direction == Direction::stopped) return Result::no_event;
        if (in.upper_open || in.lower_open) return trip(Result::limit_open);
        if (!driver.ready()) return trip(Result::driver_fault);
        if (uint32_t(now-last_ping) >= heartbeat_ms)
            return trip(Result::communication_lost);
        if (uint32_t(now-began) >= travel_ms) return trip(Result::timeout);
        return Result::no_event;
    }
    Result command(uint32_t txn, unsigned command, Inputs in, uint32_t now) {
        update(in, now);
        if (!greeted || last_txn == UINT32_MAX || txn != last_txn+1)
            return Result::bad_transaction;
        if (direction != Direction::stopped) return Result::busy;
        last_txn = txn;
        if (command != 3 && command != 4) return Result::bad_command;
        if (fault != Result::no_event) return fault;
        if (!authorized || !driver.ready()) return Result::inhibited;
        // NC contact open cannot distinguish a reached endpoint from a broken
        // circuit. Never reverse off an open switch without a verified design.
        if (in.upper_open || in.lower_open) return trip(Result::limit_open);
        auto next = command == 3 ? Direction::opening : Direction::closing;
        driver.stop();
        if (!driver.start(next)) return trip(Result::driver_fault);
        direction = next;
        began = last_ping = now;
        return Result::accepted;
    }
    void disconnect() { trip(Result::communication_lost); }
    // No method to clear a fault: recovery must be a supervised operation in
    // the final firmware/host integration. Never report verified completion.
};
}
