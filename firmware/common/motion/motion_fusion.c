/* See motion_fusion.h. SPDX-License-Identifier: Apache-2.0 */
#include "motion_fusion.h"

#include <math.h>
#include <stdlib.h>

#define DEG2RAD 0.017453292519943295f

bool motion_mount_valid(motion_mount_t m)
{
    float r[3][3] = {{0}};
    int used = 0;
    for (int i = 0; i < 3; i++) {
        int a = abs(m.map[i]);
        if (a < 1 || a > 3 || (used & (1 << a))) {
            return false;
        }
        used |= 1 << a;
        r[i][a - 1] = m.map[i] > 0 ? 1.0f : -1.0f;
    }
    float det = r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1])
              - r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0])
              + r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0]);
    return det > 0.5f;
}

void motion_mount_apply(motion_mount_t m, const float in[3], float out[3])
{
    for (int i = 0; i < 3; i++) {
        int a = abs(m.map[i]) - 1;
        out[i] = m.map[i] > 0 ? in[a] : -in[a];
    }
}

void motion_fusion_init(motion_fusion_t *f)
{
    f->q[0] = 1.0f;
    f->q[1] = f->q[2] = f->q[3] = 0.0f;
    f->ib[0] = f->ib[1] = f->ib[2] = 0.0f;
    f->kp = 2.0f;     /* fast pitch/roll convergence; a hand moves slowly compared with 100 Hz */
    f->ki = 0.02f;    /* slowly learns residual gyro bias on x and y */
    f->started = false;
}

static void normalize4(float q[4])
{
    float n = sqrtf(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
    if (n > 1e-9f) {
        for (int i = 0; i < 4; i++) {
            q[i] /= n;
        }
    } else {
        q[0] = 1.0f;
        q[1] = q[2] = q[3] = 0.0f;
    }
}

/* Start from gravity alone (yaw 0), so the first packets are already level. */
static void start_from_gravity(motion_fusion_t *f, const float a[3])
{
    float n = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    if (n < 0.5f) {
        return;
    }
    float ax = a[0] / n, ay = a[1] / n, az = a[2] / n;
    /* Shortest rotation taking the measured up vector (body frame) to world +z. */
    float w = 1.0f + az;
    if (w < 1e-6f) {                 /* upside down: half turn about x */
        f->q[0] = 0.0f; f->q[1] = 1.0f; f->q[2] = 0.0f; f->q[3] = 0.0f;
    } else {
        f->q[0] = w; f->q[1] = ay; f->q[2] = -ax; f->q[3] = 0.0f;
        normalize4(f->q);
    }
    f->started = true;
}

void motion_fusion_update(motion_fusion_t *f, const float gyro_dps[3], const float accel_g[3], float dt,
                          bool still)
{
    if (!f->started) {
        start_from_gravity(f, accel_g);
        return;
    }
    if (dt <= 0.0f || dt > 0.25f) {   /* a long gap (bus back-off): skip integration this step */
        return;
    }
    float gx = still ? 0.0f : gyro_dps[0] * DEG2RAD;
    float gy = still ? 0.0f : gyro_dps[1] * DEG2RAD;
    float gz = still ? 0.0f : gyro_dps[2] * DEG2RAD;
    float *q = f->q;

    float an = sqrtf(accel_g[0] * accel_g[0] + accel_g[1] * accel_g[1] + accel_g[2] * accel_g[2]);
    /* Trust the accelerometer only when it mostly measures gravity. */
    if (an > 0.7f && an < 1.3f) {
        float ax = accel_g[0] / an, ay = accel_g[1] / an, az = accel_g[2] / an;
        /* World up (0,0,1) seen in the body frame: third row of R(q). */
        float vx = 2.0f * (q[1] * q[3] - q[0] * q[2]);
        float vy = 2.0f * (q[0] * q[1] + q[2] * q[3]);
        float vz = q[0] * q[0] - q[1] * q[1] - q[2] * q[2] + q[3] * q[3];
        float ex = ay * vz - az * vy;
        float ey = az * vx - ax * vz;
        float ez = ax * vy - ay * vx;
        float gain = still ? 3.0f * f->kp : f->kp;
        if (f->ki > 0.0f && !still) {
            f->ib[0] += f->ki * ex * dt;
            f->ib[1] += f->ki * ey * dt;
            f->ib[2] += f->ki * ez * dt;
        }
        gx += gain * ex + f->ib[0];
        gy += gain * ey + f->ib[1];
        gz += gain * ez + f->ib[2];
    }

    float hx = 0.5f * dt * gx, hy = 0.5f * dt * gy, hz = 0.5f * dt * gz;
    float w = q[0], x = q[1], y = q[2], z = q[3];
    q[0] = w - x * hx - y * hy - z * hz;
    q[1] = x + w * hx + y * hz - z * hy;
    q[2] = y + w * hy - x * hz + z * hx;
    q[3] = z + w * hz + x * hy - y * hx;
    normalize4(q);
}
