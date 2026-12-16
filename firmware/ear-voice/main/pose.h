/*
 * The badge's motion in the hand: IMU samples -> the fusion (firmware/common/motion); the latest
 * pose for the scripts (imu()). Gestures ("shake", "tilt_left", ...) are the system shell's to see,
 * in Lua (badge_scripts/lib/gestures.lua): policy, not the kernel's.
 *
 * Frame: the badge held upright, screen toward the holder, top edge up. Angles in degrees: pitch
 * (tip) + = the top edge tips away from the holder, roll (tilt) + = the right side goes down, yaw
 * (turn) + = turned right (drifts slowly). Rates and acceleration in the device frame: x right,
 * y up (toward the top edge), z out of the screen toward the holder; the accelerometer reads +1 g
 * along up (az = +1 lying face up, -1 face down).
 *
 * Fed by imu.c on the badge (sugarat_imu, 100 Hz) and by the PC test badge. Portable: no ESP-IDF.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    float pitch, roll, yaw;      /* degrees (above) */
    float gyro[3];               /* device frame, deg/s */
    float accel[3];              /* device frame, g */
    bool still;
    uint32_t at_ms;              /* the sample's time */
} pose_state_t;

void pose_init(void);

/* One sample in the DEVICE frame (as sugarat_imu gives it), dt in seconds; still: the sensor is at
   rest (bias learned, rates small). */
void pose_sample(const float gyro_dps[3], const float accel_g[3], float dt, bool still, uint32_t now_ms);

/* fn runs (on the sampling task) when a still badge starts to move: what paces itself slowly while the
   badge is still (the shell's motion events) catches the movement's first instant, not the next tick. */
void pose_on_move(void (*fn)(void));

/* The latest, false before the first sample or after 250 ms without data. */
bool pose_get(pose_state_t *out);


#ifdef __cplusplus
}
#endif
