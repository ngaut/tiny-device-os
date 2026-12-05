/* The badge's IMU (QMI8658 through sugarat_imu, 100 Hz) feeding pose.c, on only while someone uses it:
   the shell (its gestures, while the badge is awake) or an app that calls imu(). After hal_touch_init()
   (the I2C bus). SPDX-License-Identifier: Apache-2.0 */
#pragma once
#include <stdbool.h>
#include "esp_err.h"

enum { IMU_SHELL = 1, IMU_APP = 2 };

esp_err_t imu_start(void);
void imu_want(unsigned who, bool on);       /* who: IMU_SHELL or IMU_APP */
