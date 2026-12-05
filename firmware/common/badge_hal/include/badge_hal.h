/*
 * The badge kernel's hardware: mechanisms only, no policy and no UI (the system shell, in Lua, decides
 * what a press means and what the screen shows). Taken from the vendor's board code (SDGOODS BSP,
 * Apache-2.0) without its graphics library, launcher and control center.
 *
 *   screen   hal_lcd.h: the 360 x 360 round panel (QSPI ST77916), draw a rectangle, backlight
 *   touch    the CST816 on the I2C bus, read on demand (360 x 360 coordinates)
 *   key      the power key's level
 *   power    the battery latch, power off, deep sleep (the key wakes it)
 *   flash    a write window: no I2C while flash is written (the bus would stall, and its reset trips
 *            the interrupt watchdog); the IMU asks too (hal_i2c_quiet)
 *   storage  NVS, and the 16 MB "appdata" FAT partition (/appdata/<project name>)
 *   battery  the cell's voltage (ADC1 channel 7)
 *   volume   the speaker's volume, kept in NVS
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "board_pins.h"
#include "hal_lcd.h"

#ifdef __cplusplus
extern "C" {
#endif

#define HAL_SCREEN 360                 /* the panel is HAL_SCREEN x HAL_SCREEN */

/* power */
esp_err_t hal_gpio_interrupts(void);   /* shared by panel sync and input during board startup */
void hal_power_latch(void);            /* first thing at boot: keep the battery connected */
void hal_power_off(void);              /* with the key let go (it holds power while pressed) */
void hal_deep_sleep(void);             /* the screen off, wake on the key (a cold start) */

/* the I2C bus and flash writes */
esp_err_t hal_i2c_init(void);
void hal_flash_window(int ms);         /* paired with end; ms=1 for synchronous small NVS commits */
void hal_flash_window_end(void);       /* after it (a short grace follows) */
bool hal_i2c_quiet(void);              /* a window is open: do not touch the bus now */

/* touch: false = no fresh reading (a flash window, or backing off a slow bus): keep the last */
esp_err_t hal_touch_init(void);
bool hal_touch_read(bool *down, int *x, int *y);

/* the power key */
void hal_key_init(void);               /* (after a wake from deep sleep: waits for the key to be let go) */
bool hal_key_down(void);

/* Input that wakes: the touch chip's interrupt line and the key, low = something happened. Each calls
   wake() (from an interrupt) once and is then disarmed: hal_input_rearm() arms the lines that are idle
   (high) again. They also wake the chip from light sleep. */
void hal_input_irq(void (*wake)(void));
void hal_input_rearm(void);
bool hal_touch_irq_take(void);         /* consume an interrupt, or see a still-low line */

/* storage */
void hal_nvs_ensure(void);
bool hal_appdata_available(void);
esp_err_t hal_appdata_dir(char *out, size_t out_len);    /* mounts it, makes /appdata/<project> */

/* battery and speaker */
float hal_battery_v(void);             /* 0 = unknown */
int hal_volume(void);                  /* percent */
int hal_volume_before_mute(void);
void hal_set_volume(int percent);

#ifdef __cplusplus
}
#endif
