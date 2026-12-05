/* See pose.h. SPDX-License-Identifier: Apache-2.0 */
#include "pose.h"

#include <math.h>
#include <string.h>

#include "jv_port.h"
#include "motion_fusion.h"

#define R2D 57.29577951308232f

static motion_fusion_t s_fusion;
static pose_state_t s_state;
static bool s_have;
static jv_mutex_t *s_mu;

void pose_init(void)
{
    if (!s_mu) s_mu = jv_mutex_new();
    motion_fusion_init(&s_fusion);
    s_have = false;
}


/* Tip, tilt and turn from the fusion's quaternion (body frame: x right, y away from the holder, z up). */
static void angles(const float q[4], float *pitch, float *roll, float *yaw)
{
    float w = q[0], x = q[1], y = q[2], z = q[3];
    float r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    float r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    r21 = r21 > 1 ? 1 : (r21 < -1 ? -1 : r21);
    *pitch = -asinf(r21) * R2D;
    *roll = atan2f(-r20, r22) * R2D;
    *yaw = -atan2f(-r01, r11) * R2D;
}

void pose_sample(const float dev_g[3], const float dev_a[3], float dt, bool still, uint32_t now)
{
    if (!s_mu) pose_init();
    float g[3], a[3];                              /* the fusion's body frame */
    motion_mount_apply(MOTION_MOUNT_HAND, dev_g, g);
    motion_mount_apply(MOTION_MOUNT_HAND, dev_a, a);
    motion_fusion_update(&s_fusion, g, a, dt, still);
    pose_state_t st;
    angles(s_fusion.q, &st.pitch, &st.roll, &st.yaw);
    memcpy(st.gyro, dev_g, sizeof st.gyro);
    memcpy(st.accel, dev_a, sizeof st.accel);
    st.still = still;
    st.at_ms = now;
    jv_lock(s_mu);
    s_state = st;
    s_have = true;
    jv_unlock(s_mu);
}

bool pose_get(pose_state_t *out)
{
    if (!s_mu) return false;
    jv_lock(s_mu);
    bool have = s_have;
    if (have) *out = s_state;
    jv_unlock(s_mu);
    return have;
}
