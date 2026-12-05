/* See imu.h. SPDX-License-Identifier: Apache-2.0 */
#include "imu.h"

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/task.h"
#include "sugarat_imu.h"

#include "pose.h"
#include "jv_port.h"
#include <stdatomic.h>

static const char *TAG = "imu";

static TaskHandle_t s_pose;
static volatile unsigned s_want;                    /* who wants the sensor: IMU_SHELL | IMU_APP */
static atomic_bool s_on;
static jv_mutex_t *s_sampling;

static void imu_task(void *arg)
{
    int64_t last_us = 0;
    TickType_t wake = xTaskGetTickCount();
    for (;;) {
        if (!s_on) {                                /* nobody wants it: sleep until someone does */
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            wake = xTaskGetTickCount();
            last_us = 0;
            continue;
        }
        if (!xTaskDelayUntil(&wake, pdMS_TO_TICKS(10))) wake=xTaskGetTickCount();
        sugarat_imu_state_t st;
        jv_lock(s_sampling);
        if (!s_on || !sugarat_imu_get_state(&st) || !st.running || !st.samples ||
            st.sampled_us == last_us) {
            jv_unlock(s_sampling);
            continue;
        }
        int64_t now_us = st.sampled_us;
        float dt = last_us ? (now_us - last_us) / 1e6f : 0.01f;
        last_us = now_us;
        float dev_g[3] = {st.gyro_dps.x, st.gyro_dps.y, st.gyro_dps.z};
        float dev_a[3] = {st.accel_g.x, st.accel_g.y, st.accel_g.z};
        bool still = st.still && st.gyro_bias_learned
                     && dev_g[0] * dev_g[0] + dev_g[1] * dev_g[1] + dev_g[2] * dev_g[2] < 9.0f;
        pose_sample(dev_g, dev_a, dt, still, (uint32_t)(now_us / 1000));
        jv_unlock(s_sampling);
    }
}

static esp_err_t sensor_on(void)
{
    sugarat_imu_config_t cfg = sugarat_imu_default_config();
    cfg.sample_hz = 100;
    cfg.step_detection = false;
    return sugarat_imu_start(&cfg);
}

/* On or off as wanted. The sampling task and its I2C stop when off; the fusion task sleeps. */
void imu_want(unsigned who, bool on)
{
    unsigned want = on ? s_want | who : s_want & ~who;
    s_want = want;
    if (!s_pose || (want != 0) == s_on) return;
    if (want) {
        esp_err_t err = sensor_on();
        if (err != ESP_OK) {
            ESP_LOGW(TAG, "IMU start failed: %s", esp_err_to_name(err));
            return;
        }
        s_on = true;
        xTaskNotifyGive(s_pose);
        ESP_LOGI(TAG, "motion sensor on");
    } else {
        jv_lock(s_sampling);
        s_on = false;
        pose_init(); /* invalidate the cached reading and reseed from gravity on wake */
        jv_unlock(s_sampling);
        sugarat_imu_stop();
        ESP_LOGI(TAG, "motion sensor off (nobody uses it)");
    }
}

esp_err_t imu_start(void)
{
    pose_init();
    s_sampling=jv_mutex_new();
    if (!s_sampling) return ESP_ERR_NO_MEM;
    esp_err_t err = sensor_on();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "IMU start failed: %s", esp_err_to_name(err));
        return err;
    }
    s_on = true;
    s_want = IMU_SHELL;                             /* (until the shell says what it needs) */
    /* The fusion's task never touches flash: its stack can be in PSRAM (internal RAM is the
       display's). Priority above the script and the screen. */
    if (xTaskCreatePinnedToCoreWithCaps(imu_task, "pose", 4096, NULL, 6, &s_pose, tskNO_AFFINITY,
                                        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) != pdPASS)
        return ESP_ERR_NO_MEM;
    return ESP_OK;
}
