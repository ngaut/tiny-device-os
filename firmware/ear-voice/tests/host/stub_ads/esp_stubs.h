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
static inline void *heap_caps_malloc(size_t n, int c) { (void)c; return malloc(n); }
uint32_t esp_rom_crc32_le(uint32_t crc, const uint8_t *buf, uint32_t len);
const char *esp_err_to_name(esp_err_t e);
typedef struct { char project_name[32]; } esp_app_desc_t;
const esp_app_desc_t *esp_app_get_description(void);
esp_err_t esp_vfs_fat_info(const char *base, uint64_t *total, uint64_t *freeb);
typedef int nvs_handle_t;
#define NVS_READWRITE 1
esp_err_t nvs_open(const char *ns, int mode, nvs_handle_t *h);
esp_err_t nvs_get_u32(nvs_handle_t h, const char *k, uint32_t *v);
esp_err_t nvs_set_u32(nvs_handle_t h, const char *k, uint32_t v);
esp_err_t nvs_commit(nvs_handle_t h);
void nvs_close(nvs_handle_t h);
bool hal_appdata_available(void);
esp_err_t hal_appdata_dir(char *out, size_t out_len);
void hal_flash_window(int ms);
void hal_flash_window_end(void);
