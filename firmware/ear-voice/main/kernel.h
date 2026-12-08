/*
 * The kernel's main task handles input, actions and frame deadlines.
 * A separate task composes the screen and waits for LCD transfers.
 *
 *   - wakes on a touch or button interrupt and polls during a press;
 *   - schedules the shell and app independently and combines their 360 x 360 layers;
 *   - does what the shell asked for that needs this task (home while offline, power off, sleep);
 *   - keeps one guarantee whatever the shell does: three clicks power off;
 *   - without a shell, safe mode: status, say Jarvis or hold the key to talk, the
 *     key twice for home.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once
#include "debug_gesture.h"

void kernel_run(void);      /* never returns */
/* USB worker only. Runs on the input loop, waits for release/cancel (<=7 s).
 * NULL means released; an error means rejected/cancelled. Never retries. */
const char *kernel_debug_gesture(const debug_gesture_t *gesture);

#include "debug_touch_capture.h"
const char *kernel_touch_batch(const char *action, uint32_t id, uint32_t after, touch_batch_t *batch);
