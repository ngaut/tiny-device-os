/*
 * 谷仓共创计划 · 谷仓 SDGOODS 开放平台基础工程
 * 平台层（板级支持包 BSP）
 * https://github.com/SDGOODS/SDGOODS-ESP32S3
 *
 * Copyright (c) 2026 深圳希德创新网络有限公司 (SDGOODS)
 * 「谷仓共创计划」与「谷仓 SDGOODS 开放平台」项目、谷仓次元屏（谷仓电子徽章）设备，
 *   以及本基础代码的著作权与相关权利，均归深圳希德创新网络有限公司所有。
 * SPDX-License-Identifier: Apache-2.0
 *
 * 本文件属于平台层，以 Apache-2.0 发布：可自由商用、可闭源分发，
 * 只需保留本声明并携带 NOTICE 文件。详见 LICENSING.md。
 */

#pragma once

#include "esp_err.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_st77916.h"
#include "board_pins.h"
#include "driver/ledc.h"
#include "driver/spi_master.h"

#define LCD_WIDTH       360
#define LCD_HEIGHT      360
#define LCD_COLOR_BITS  16

#define LCD_SPI_HOST               SPI2_HOST
#define LCD_SPI_MODE               0
/* Transactions in flight: 2. PSRAM is outside the S3's DMA window, so spi_master allocates an internal
 * bounce buffer for every transaction in flight from PSRAM, and a failed allocation drops that chunk.
 * The bus rounds max_transfer_sz up to whole DMA descriptors (4092 B, at least one), so each chunk is
 * 4092 B whatever LCD_SPI_MAX_TRANSFER_SIZE says, and its bounce buffer ~4 KB: the direct path needs
 * 2 x 4 KB of contiguous internal DMA memory (hal_lcd.c's direct_path_ok). Two overlap one chunk's
 * copy with the next one's transfer. Keep Wi-Fi's static RX buffers low (sdkconfig) so that memory
 * stays free. */
#define LCD_SPI_TRANS_QUEUE_SZ     2
#define LCD_SPI_CMD_BITS           32
#define LCD_SPI_PARAM_BITS         8
/* The largest transaction asked for. Below 4092 it still gives one 4092 B descriptor (see above), so
   the smallest value takes the least descriptor memory; it cannot shrink the bounce buffers. */
#define LCD_SPI_MAX_TRANSFER_SIZE  512

#define LEDC_HS_TIMER        LEDC_TIMER_0
#define LEDC_LS_MODE         LEDC_LOW_SPEED_MODE
#define LEDC_HS_CH0_CHANNEL  LEDC_CHANNEL_0
#define LEDC_ResolutionRatio LEDC_TIMER_10_BIT   /* (hal_lcd.c: RC_FAST, kept on in light sleep) */
#define LEDC_MAX_Duty        ((1 << LEDC_ResolutionRatio) - 1)

void hal_lcd_init_panel(void);
/* Draw the rectangle x1..x2, y1..y2 (exclusive) of RGB565 pixels and wait until it is sent. From PSRAM
   it goes directly when the heap allows, else through the driver's own DMA band; a large isolated
   change starts at the panel's refresh edge. */
esp_err_t hal_lcd_draw_bitmap_safe(int x1, int y1, int x2, int y2, const void *color_data);
void hal_lcd_set_backlight(uint8_t light);   /* percent */
uint8_t hal_lcd_get_backlight(void);

/* Cumulative tearing-effect waits and timeouts. */
void hal_lcd_te_stats(uint32_t *waits, uint32_t *timeouts);
