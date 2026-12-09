/* jv_port.h on the badge: FreeRTOS, NVS, esp_random, PSRAM. SPDX-License-Identifier: Apache-2.0 */
#include <dirent.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_crt_bundle.h"
#include "esp_tls.h"
#include "mbedtls/x509_crt.h"
#include "wifi.h"
#include "lwip/sockets.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"
#include "badge_hal.h"


#include "app_data_store.h"

#include "jv_port.h"
#include "jv_tls_usb.h"

#define NS "jarvis"

struct jv_mutex { SemaphoreHandle_t s; };
struct jv_event { SemaphoreHandle_t s; };

jv_event_t *jv_event_new(void)
{
    jv_event_t *e = calloc(1, sizeof *e);
    if (e && !(e->s = xSemaphoreCreateBinary())) {
        free(e);
        e = NULL;
    }
    return e;
}
void jv_event_set(jv_event_t *e) { xSemaphoreGive(e->s); }
void jv_event_wait(jv_event_t *e, uint32_t ms)
{
    TickType_t t = pdMS_TO_TICKS(ms);
    xSemaphoreTake(e->s, t ? t : 1);
}

uint32_t jv_now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }
uint32_t jv_now_us(void) { return (uint32_t)esp_timer_get_time(); }

void jv_sleep_ms(uint32_t ms) { vTaskDelay(pdMS_TO_TICKS(ms) ? pdMS_TO_TICKS(ms) : 1); }

uint32_t jv_random(void) { return esp_random(); }

bool jv_net_up(void)
{
    return wifi_ready();
}

/* ------------------------------------------------------------------ TLS (wss://) */
/* esp_tls with the certificate bundle (mbedTLS's buffers in PSRAM: CONFIG_MBEDTLS_EXTERNAL_MEM_ALLOC). The
   socket stays blocking, with 3 s send and receive timeouts; a receive first waits on select(). */
static void *tcp_tls_open(const char *host, uint16_t port, uint32_t timeout_ms)
{
    esp_tls_cfg_t cfg = {.crt_bundle_attach = esp_crt_bundle_attach, .timeout_ms = (int)timeout_ms};
    esp_tls_t *t = esp_tls_init();
    if (!t) return NULL;
    if (esp_tls_conn_new_sync(host, (int)strlen(host), port, &cfg, t) != 1) {
        esp_tls_error_handle_t handle=NULL;
        int code=0, flags=0;
        esp_err_t error=ESP_FAIL;
        if (esp_tls_get_error_handle(t,&handle)==ESP_OK)
            error=esp_tls_get_and_clear_last_error(handle,&code,&flags);
        /* ESP-TLS only copies verify flags when a peer certificate survives
           the failed handshake. mbedTLS can retain the result without it. */
        mbedtls_ssl_context *ssl=esp_tls_get_ssl_context(t);
        uint32_t result=ssl ? mbedtls_ssl_get_verify_result(ssl) : UINT32_MAX;
        if (!flags && result!=UINT32_MAX) flags=(int)result;
        ESP_LOGW("jarvis", "TLS failed %s:%u: %s, code=-0x%x, verify=0x%x",
                 host,port,esp_err_to_name(error),code<0 ? -code : code,(unsigned)flags);
        if (flags) {
            char reason[256];
            mbedtls_x509_crt_verify_info(reason,sizeof reason,"",(uint32_t)flags);
            ESP_LOGW("jarvis", "TLS certificate: %s",reason);
        }
        esp_tls_conn_destroy(t);
        errno=error==ESP_ERR_ESP_TLS_CONNECTION_TIMEOUT ? ETIMEDOUT : EIO;
        return NULL;
    }
    int fd = -1;
    if (esp_tls_get_conn_sockfd(t, &fd) == ESP_OK && fd >= 0) {
        int one = 1;
        struct timeval tv = {.tv_sec = 3};
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);   /* 20 ms audio frames: no Nagle delay */
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    }
    return t;
}

static int tcp_tls_send(void *tls, const void *data, size_t len)
{
    const uint8_t *p = data;
    while (len) {
        ssize_t w = esp_tls_conn_write(tls, p, len);
        if (w == ESP_TLS_ERR_SSL_WANT_WRITE || w == ESP_TLS_ERR_SSL_WANT_READ) continue;
        if (w <= 0) return -1;
        p += w;
        len -= (size_t)w;
    }
    return 0;
}

static int tcp_tls_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms)
{
    if (esp_tls_get_bytes_avail(tls) <= 0) {       /* nothing decrypted waiting: wait for the socket */
        int fd = -1;
        if (esp_tls_get_conn_sockfd(tls, &fd) != ESP_OK || fd < 0) return -1;
        fd_set rs;
        FD_ZERO(&rs);
        FD_SET(fd, &rs);
        struct timeval tv = {.tv_sec = timeout_ms / 1000, .tv_usec = (timeout_ms % 1000) * 1000};
        int r = select(fd + 1, &rs, NULL, NULL, &tv);
        if (r < 0) return -1;
        if (r == 0) return 0;
    }
    ssize_t n = esp_tls_conn_read(tls, buf, cap);
    if (n > 0) return (int)n;
    if (n == ESP_TLS_ERR_SSL_WANT_READ || n == ESP_TLS_ERR_SSL_WANT_WRITE) return 0;
    return -1;                                     /* 0: closed by the server; below: an error */
}

typedef struct { bool usb; void *tls; } tls_connection_t;

void *jv_tls_open(const char *host, uint16_t port, uint32_t timeout_ms, bool via_usb)
{
    tls_connection_t *t=calloc(1,sizeof *t);
    if (!t) return NULL;
    t->usb=via_usb;
    t->tls=via_usb ? jv_tls_usb_open(host,timeout_ms) : tcp_tls_open(host,port,timeout_ms);
    if (!t->tls) { int why=errno; free(t); errno=why; return NULL; }
    return t;
}

int jv_tls_send(void *tls, const void *data, size_t len)
{
    tls_connection_t *t=tls;
    return t->usb ? jv_tls_usb_send(t->tls,data,len) : tcp_tls_send(t->tls,data,len);
}

int jv_tls_recv(void *tls, void *buf, size_t cap, uint32_t timeout_ms)
{
    tls_connection_t *t=tls;
    return t->usb ? jv_tls_usb_recv(t->tls,buf,cap,timeout_ms) : tcp_tls_recv(t->tls,buf,cap,timeout_ms);
}

void jv_tls_close(void *tls)
{
    tls_connection_t *t=tls;
    if (!t) return;
    if (t->usb) jv_tls_usb_close(t->tls);
    else esp_tls_conn_destroy(t->tls);
    free(t);
}

void jv_log(const char *fmt, ...)
{
    char buf[160];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    ESP_LOGI("jarvis", "%s", buf);
}

jv_mutex_t *jv_mutex_new(void)
{
    jv_mutex_t *m = malloc(sizeof *m);
    if (m) m->s = xSemaphoreCreateMutex();
    return m && m->s ? m : NULL;
}
void jv_lock(jv_mutex_t *m) { xSemaphoreTake(m->s, portMAX_DELAY); }
void jv_unlock(jv_mutex_t *m) { xSemaphoreGive(m->s); }

/* One key per kind of Jarvis: pairing with a Mac's local Jarvis (Jarvis host "") never replaces
   the Cloud key, so the Mac can switch the badge back and forth (usb_debug "jarvis.host"). The
   host comes from NVS ("badge"/"jarvis_host", as wifi.c keeps it), never from a Wi-Fi task that
   may not have started. A key from before this belongs to the Jarvis the badge used then. */
static const char *key_slot(void)
{
    char host[64];
    size_t n = sizeof host;
    nvs_handle_t h;
    if (nvs_open("badge", NVS_READONLY, &h) != ESP_OK) return "key";
    bool set = nvs_get_str(h, "jarvis_host", host, &n) == ESP_OK;
    nvs_close(h);
    const char *slot = set && !host[0] ? "key_local" : "key";
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return slot;
    uint8_t done = 0;
    if (nvs_get_u8(h, "key_kinds", &done) != ESP_OK) {       /* once */
        char old[128];
        size_t m = sizeof old;
        hal_flash_window(150);
        if (!strcmp(slot, "key_local") && nvs_get_str(h, "key", old, &m) == ESP_OK) {
            nvs_set_str(h, "key_local", old);
            nvs_erase_key(h, "key");
        }
        nvs_set_u8(h, "key_kinds", 1);
        nvs_commit(h);
        hal_flash_window_end();
    }
    nvs_close(h);
    return slot;
}

bool jv_key_load(char *buf, size_t size)
{
    hal_nvs_ensure();
    const char *slot = key_slot();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = size;
    bool ok = nvs_get_str(h, slot, buf, &n) == ESP_OK && buf[0];
    nvs_close(h);
    return ok;
}

bool jv_key_save(const char *key)
{
    hal_nvs_ensure();
    const char *slot = key_slot();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    hal_flash_window(150);               /* a flash write: badge_hal.h */
    bool ok = nvs_set_str(h, slot, key) == ESP_OK && nvs_commit(h) == ESP_OK;
    hal_flash_window_end();
    nvs_close(h);
    return ok;
}

/* The script: a file in the app's appdata directory (app_data_store: atomic and CRC-checked), else an NVS blob (the 24 KB NVS partition: at most 8 KB; a larger script runs but is not
   kept, and Jarvis sends it again after a restart). One kept in NVS by an earlier firmware moves
   to the file. Flash writes happen inside the HAL's flash window (badge_hal.h). */
#define SCRIPT_FILE "script.lua"
#define SCRIPT_NVS_MAX (8 * 1024)

static bool nvs_script_load(char **code)
{
    hal_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = 0;
    bool ok = nvs_get_blob(h, "script", NULL, &n) == ESP_OK && n > 0 && n <= SCRIPT_NVS_MAX;
    if (ok) {
        *code = jv_alloc_big(n + 1);
        ok = *code && nvs_get_blob(h, "script", *code, &n) == ESP_OK;
        if (ok) {
            (*code)[n] = 0;
        } else {
            free(*code);
            *code = NULL;
        }
    }
    nvs_close(h);
    return ok;
}

static bool nvs_script_save(const char *code)     /* "" removes it */
{
    hal_nvs_ensure();
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) != ESP_OK) return false;
    size_t n = code ? strlen(code) : 0, old = 0;
    esp_err_t probe = nvs_get_blob(h, "script", NULL, &old);
    if (probe != ESP_OK && probe != ESP_ERR_NVS_NOT_FOUND) { nvs_close(h); return false; }
    bool had = probe == ESP_OK;
    if (!n && !had) {                              /* nothing to remove: no flash write */
        nvs_close(h);
        return true;
    }
    hal_flash_window(n ? 400 : 150);
    bool ok;
    if (!n) {
        ok = nvs_erase_key(h, "script") == ESP_OK;
    } else {
        ok = n <= SCRIPT_NVS_MAX && nvs_set_blob(h, "script", code, n) == ESP_OK;
        if (!ok && had) nvs_erase_key(h, "script");     /* not an older script either */
    }
    ok = nvs_commit(h) == ESP_OK && ok;
    hal_flash_window_end();
    nvs_close(h);
    return ok;
}

bool jv_script_pause(char digest[65], bool write)
{
    hal_nvs_ensure();
    nvs_handle_t h;
    esp_err_t rc = nvs_open(NS, write ? NVS_READWRITE : NVS_READONLY, &h);
    if (!write) digest[0] = 0;
    if (rc != ESP_OK) return !write && rc == ESP_ERR_NVS_NOT_FOUND;
    if (write) {
        hal_flash_window(1);
        rc = nvs_set_str(h, "paused_app", digest);
        if (rc == ESP_OK) rc = nvs_commit(h);
        hal_flash_window_end();
    } else {
        size_t n = 65;
        rc = nvs_get_str(h, "paused_app", digest, &n);
        if (rc == ESP_ERR_NVS_NOT_FOUND) rc = ESP_OK;
    }
    nvs_close(h);
    return rc == ESP_OK;
}

bool jv_script_store_load(char **code)
{
    *code = NULL;
    size_t n;
    if (app_data_store_open()) {
        if (app_data_store_load(SCRIPT_FILE, code, &n)) return true;
        if (app_data_store_missing(SCRIPT_FILE) && nvs_script_load(code)) {               /* kept by an earlier firmware: move it */
            if (app_data_store_save(SCRIPT_FILE, *code, strlen(*code))) nvs_script_save("");
            return true;
        }
        return false;
    }
    return !app_data_store_unavailable() && nvs_script_load(code);
}

bool jv_script_store_save(const char *code)
{
    size_t n = code ? strlen(code) : 0;
    if (app_data_store_open()) {
        /* Remove the legacy copy first so load cannot resurrect it after a restart. */
        if (!n) return nvs_script_save("") && app_data_store_delete(SCRIPT_FILE);
        if (!app_data_store_save(SCRIPT_FILE, code, n)) return false;
        nvs_script_save("");                       /* no second copy (a no-op when there is none) */
        return true;
    }
    return !app_data_store_unavailable() && nvs_script_save(code);
}

/* The files: "lib-<name>" in the app's appdata directory (app_data_store: header, CRC, atomic
   replace). Without appdata nothing is kept. */
static void file_path(const char *name, char out[40]) { snprintf(out, 40, "lib-%s", name); }

bool jv_file_load(const char *name, char **data, size_t *len)
{
    char p[40];
    file_path(name, p);
    *data = NULL;
    return app_data_store_open() && app_data_store_load(p, data, len);
}

bool jv_file_missing(const char *name)
{
    char key[40];
    file_path(name,key);
    return app_data_store_missing(key);
}

bool jv_file_save(const char *name, const void *data, size_t len)
{
    char p[40];
    file_path(name, p);
    return app_data_store_open() && app_data_store_save(p, data, len);
}

int jv_file_list(char names[][JV_FILE_NAME_MAX + 1], int max)
{
    if (!app_data_store_open() || !app_data_store_dir()[0]) return 0;
    DIR *d = opendir(app_data_store_dir());
    if (!d) return 0;
    int n = 0;
    for (struct dirent *e; n < max && (e = readdir(d));) {
        const char *s = e->d_name;
        size_t k = strlen(s);
        if (strncmp(s, "lib-", 4) || k <= 4 || k - 4 > JV_FILE_NAME_MAX || strchr(s, '.')) continue;   /* (not "*.new") */
        snprintf(names[n++], JV_FILE_NAME_MAX + 1, "%s", s + 4);
    }
    closedir(d);
    return n;
}

void jv_key_erase(void)
{
    const char *slot = key_slot();       /* (only this kind of Jarvis's key) */
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) == ESP_OK) {
        hal_flash_window(150);
        nvs_erase_key(h, slot);
        nvs_commit(h);
        hal_flash_window_end();
        nvs_close(h);
    }
}

bool jv_storage_thread_start(void (*fn)(void *arg), void *arg)
{
    return xTaskCreateWithCaps(fn, "jv_storage", 8192, arg, 1, NULL,
                               MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) == pdPASS;
}

bool jv_thread_start(const char *name, void (*fn)(void *arg), void *arg, size_t stack)
{
    /* Priority 1, on whichever CPU is free (the shell's input check, sys("input"), keeps a late timer
       from taking a tap); the stack in PSRAM. */
    return xTaskCreatePinnedToCoreWithCaps(fn, name, stack, arg, 1, NULL, tskNO_AFFINITY,
                                           MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) == pdPASS;
}

/* Survives a panic or watchdog reset (not a power cycle: then it holds garbage, rarely the mark). */
static RTC_NOINIT_ATTR uint32_t s_script_mark;
#define SCRIPT_MARK 0x5c217a11u

void jv_script_running(bool on) { s_script_mark = on ? SCRIPT_MARK : 0; }

bool jv_script_crashed(void)
{
    esp_reset_reason_t r = esp_reset_reason();
    bool crashed = s_script_mark == SCRIPT_MARK &&
                   (r == ESP_RST_PANIC || r == ESP_RST_INT_WDT || r == ESP_RST_TASK_WDT || r == ESP_RST_WDT);
    s_script_mark = 0;
    return crashed;
}

void *jv_alloc_big(size_t size)
{
    return heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

void *jv_realloc_slow(void *p, size_t size)
{
    if (!size) {
        free(p);
        return NULL;
    }
    return heap_caps_realloc(p, size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}
