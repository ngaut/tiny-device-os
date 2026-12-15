/*
 * Sugarat IMU component for the SDGOODS ESP32-S3 round badge (QMI8658, shared I2C bus).
 * SPDX-License-Identifier: Apache-2.0
 *
 * Ownership: one sampling task owns QMI8658 configuration while running. The I2C
 * port itself is installed by the board (hal_touch_init); this component only issues
 * transactions on that port, so start it after hal_touch_init().
 *
 * Bus sharing: reads use a 90 ms timeout and back off (20 ms steps, up to 300 ms) after a
 * slow or failed read, matching the touch driver, so flash writes never trigger repeated
 * I2C bus resets. Samples are skipped during back-off.
 *
 * Axes: values are reported in the device frame produced by axis_map: +X toward the
 * screen's right edge, +Y toward its top edge, +Z out of the screen. The default map
 * {2, -1, 3} matches the SDGOODS round badge mounting; other boards supply their own.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/** Three-axis value in the device frame. */
typedef struct {
    float x;
    float y;
    float z;
} sugarat_imu_vec3_t;

/** Runtime configuration; obtain defaults from sugarat_imu_default_config(). */
typedef struct {
    /** Sampling rate in Hz (10..200). The effective rate is limited by the FreeRTOS tick. */
    uint16_t sample_hz;
    /**
     * Device axis i takes chip axis |axis_map[i]| (1=X, 2=Y, 3=Z) with the sign of
     * axis_map[i]. {1, 2, 3} reports the chip frame; {2, -1, 3} rotates by 90 degrees.
     */
    int8_t axis_map[3];
    /** Rest duration after which the device counts as still (and the gyro bias is refined). */
    uint16_t still_ms;
    /** Rest limits: gyro magnitude and acceleration deviation from 1 g. */
    float still_gyro_dps;
    float still_accel_g;
} sugarat_imu_config_t;

/** Snapshot copied out of the sampling task. */
typedef struct {
    bool running;
    sugarat_imu_vec3_t accel_g;  /* filtered acceleration */
    sugarat_imu_vec3_t gyro_dps; /* bias-corrected angular rate */
    bool still;
    bool gyro_bias_learned;      /* at least one rest period refined the gyro bias */
    sugarat_imu_vec3_t gyro_bias_dps; /* kept across a stop and start */
    uint32_t samples;
    int64_t sampled_us;          /* acquisition time, before any bus backoff */
    uint32_t read_errors;
    float sample_hz;             /* samples counted over the last second */
} sugarat_imu_state_t;

/**
 * Default configuration tuned for a hand-held or worn badge.
 * @returns Configuration with the SDGOODS round badge axis map.
 */
sugarat_imu_config_t sugarat_imu_default_config(void);

/**
 * Probe and configure the QMI8658, then start sampling.
 * @param config Configuration copied by the component; NULL uses defaults.
 * @returns ESP_OK; ESP_ERR_INVALID_STATE if already running; ESP_ERR_NOT_FOUND when
 *          WHO_AM_I does not identify a QMI8658; ESP_ERR_INVALID_ARG for invalid
 *          values; I2C errors from the probe; ESP_ERR_NO_MEM when the task cannot start.
 */
esp_err_t sugarat_imu_start(const sugarat_imu_config_t *config);

/** Stop sampling and wait for the task to exit. Safe to call when stopped. */
void sugarat_imu_stop(void);

/**
 * Copy the latest state.
 * @param out Destination snapshot.
 * @returns false when out is NULL; otherwise true, with out->running indicating activity.
 */
bool sugarat_imu_get_state(sugarat_imu_state_t *out);

#ifdef __cplusplus
}
#endif
