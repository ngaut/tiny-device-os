#pragma once
#include <stdint.h>
#include <stdbool.h>

/* Each VM owns a cadence. Only the kernel advances these clocks. Times
   wrap with the microsecond counter; late frames are coalesced, never queued. */
typedef struct {
    uint32_t period, due;
} frame_clock_t;

/* Reserve a quarter of a busy script task for events, shell frames and idle.
   Smooth render cost so a single slow frame does not stall the next gesture. */
static inline uint32_t frame_budget(uint32_t previous, uint32_t elapsed)
{
    if (elapsed > 100000) elapsed = 100000;
    uint32_t estimate = elapsed + elapsed / 3;
    return previous ? (7 * previous + estimate) / 8 : estimate;
}

static inline uint32_t frame_wait(frame_clock_t *clock, uint32_t now, unsigned fps,
                                  uint32_t budget, bool take)
{
    uint32_t period = fps ? 1000000u / fps : 0;
    if (period != clock->period) {
        clock->due = now;
        clock->period = period;
    }
    if (!period) return UINT32_MAX;
    int32_t left = (int32_t)(clock->due - now);
    if (left > 0) return (uint32_t)left;
    if (take) {
        /* Changes in measured cost affect only the next slot. Restarting
           the clock on each new estimate would defeat the pacing. */
        if (period < budget) period = budget;
        /* Preserve phase across OS tick rounding. Drop missed slots after a stall. */
        uint32_t late = now - clock->due;
        clock->due = (late < period ? clock->due : now) + period;
    }
    return 0;
}
