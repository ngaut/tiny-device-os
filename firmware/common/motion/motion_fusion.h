/*
 * Orientation fusion for the badge held in the hand: 6-axis Mahony filter (gyro + accelerometer).
 * Plain C with no ESP-IDF dependency, so it runs on a PC too.
 *
 * Frames
 *   device frame: the sugarat_imu frame (+X screen right edge, +Y screen top edge, +Z out of the
 *                 screen, toward the holder)
 *   body frame:   x right, y away from the holder (behind the screen), z up (the top edge), when the
 *                 badge is held upright with its screen toward the holder (MOTION_MOUNT_HAND)
 *   world frame:  z up; yaw is arbitrary and drifts slowly (there is no magnetometer)
 *
 * The quaternion q (w, x, y, z) rotates body-frame vectors into the world frame.
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Body axis i = sign(map[i]) * device axis |map[i]| (1 = X, 2 = Y, 3 = Z). */
typedef struct {
    signed char map[3];
} motion_mount_t;

/* In the hand, screen toward the holder, top edge up: body x = dev X, body y = -dev Z, body z = dev Y. */
#define MOTION_MOUNT_HAND ((motion_mount_t){{1, -3, 2}})

typedef struct {
    float q[4];        /* w, x, y, z */
    float kp, ki;      /* Mahony gains */
    float ib[3];       /* integral feedback (rad/s) */
    bool started;
} motion_fusion_t;

/* True when the map is a proper rotation (each axis used once, determinant +1). */
bool motion_mount_valid(motion_mount_t m);

/* out = M * in, with the axis map above. */
void motion_mount_apply(motion_mount_t m, const float in[3], float out[3]);

void motion_fusion_init(motion_fusion_t *f);

/*
 * One step. gyro_dps and accel_g are in the body frame; dt in seconds.
 * still: the sensor is at rest; the gyro is then not integrated (stops yaw creeping),
 * while the accelerometer keeps correcting pitch and roll.
 */
void motion_fusion_update(motion_fusion_t *f, const float gyro_dps[3], const float accel_g[3], float dt,
                          bool still);

#ifdef __cplusplus
}
#endif
