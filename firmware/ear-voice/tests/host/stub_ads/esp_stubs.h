/* Just enough of ESP-IDF and the badge HAL to run main/app_data_store.c on a PC
   (test_app_data_store.c). */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_LOGI(tag, ...) (printf("I %s: ", tag), printf(__VA_ARGS__), printf("\n"))
#define ESP_LOGW(tag, ...) (printf("W %s: ", tag), printf(__VA_ARGS__), printf("\n"))
#define ESP_LOGE(tag, ...) (printf("E %s: ", tag), printf(__VA_ARGS__), printf("\n"))
#define MALLOC_CAP_INTERNAL 1
#define MALLOC_CAP_DMA 2
#define MALLOC_CAP_SPIRAM 4
#define MALLOC_CAP_8BIT 8
static inline size_t heap_caps_get_free_size(int c) { (void)c; return 100000; }
static inline size_t heap_caps_get_largest_free_block(int c) { (void)c; return 50000; }
void *heap_caps_malloc(size_t n, int caps);
uint32_t esp_rom_crc32_le(uint32_t crc, const uint8_t *buf, uint32_t len);
typedef struct { char project_name[32]; } esp_app_desc_t;
const esp_app_desc_t *esp_app_get_description(void);
bool hal_appdata_available(void);
esp_err_t hal_appdata_dir(char *out, size_t out_len);
void hal_flash_window(int ms);
void hal_flash_window_end(void);
