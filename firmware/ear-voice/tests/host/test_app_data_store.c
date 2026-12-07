/* main/app_data_store.c's file store on a PC (stub_ads/: ESP-IDF and the platform stubbed, the
   appdata directory a temp dir): atomic replace, a restart between unlink and rename, damage. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <signal.h>
#include <sys/resource.h>

#include "kernel_abi.h"
#include "app_data_store.h"
#include "app_source_store.h"
#include "jv_crypto.h"
#include "esp_stubs.h"

static size_t psram_limit = SIZE_MAX;
static unsigned psram_allocations;
void *heap_caps_malloc(size_t n, int caps)
{
    if (caps != (MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)) abort();
    psram_allocations++;
    return n > psram_limit ? NULL : malloc(n);
}

static char g_dir[256];
static int g_window, g_window_open;
static int fails, checks;
#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %d: ", __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

uint32_t esp_rom_crc32_le(uint32_t crc, const uint8_t *buf, uint32_t len)
{
    crc = ~crc;
    while (len--) {
        crc ^= *buf++;
        for (int k = 0; k < 8; k++) crc = crc & 1 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
    }
    return ~crc;
}
const char *esp_err_to_name(esp_err_t e) { return e ? "ERR" : "OK"; }
const esp_app_desc_t *esp_app_get_description(void) { static esp_app_desc_t d = {"helmet_ear_voice"}; return &d; }
esp_err_t esp_vfs_fat_info(const char *b, uint64_t *t, uint64_t *f) { (void)b; *t = *f = 0; return ESP_FAIL; }
esp_err_t nvs_open(const char *n, int m, nvs_handle_t *h) { (void)n; (void)m; (void)h; return ESP_FAIL; }
esp_err_t nvs_get_u32(nvs_handle_t h, const char *k, uint32_t *v) { (void)h; (void)k; (void)v; return ESP_FAIL; }
esp_err_t nvs_set_u32(nvs_handle_t h, const char *k, uint32_t v) { (void)h; (void)k; (void)v; return ESP_FAIL; }
esp_err_t nvs_commit(nvs_handle_t h) { (void)h; return ESP_FAIL; }
void nvs_close(nvs_handle_t h) { (void)h; }
static bool present=true, mount_failure=false;
bool hal_appdata_available(void) { return present; }
esp_err_t hal_appdata_dir(char *out, size_t n)
{
    if (mount_failure) return ESP_FAIL;
    snprintf(out, n, "%s/%s", g_dir, esp_app_get_description()->project_name);
    char cmd[600];
    snprintf(cmd, sizeof cmd, "mkdir -p '%s'", out);
    return system(cmd) == 0 ? ESP_OK : ESP_FAIL;
}
void hal_flash_window(int ms) { g_window = ms; g_window_open++; }
void hal_flash_window_end(void) { g_window_open--; }

static char *path(const char *name)           /* two buffers: rename(path(a), path(b)) */
{
    static char p[2][400];
    static int k;
    k ^= 1;
    snprintf(p[k], sizeof p[k], "%s/helmet_ear_voice/%s", g_dir, name);
    return p[k];
}

void *jv_alloc_big(size_t n) { return malloc(n); }
uint32_t jv_random(void) { abort(); } /* Source verification only uses SHA-256. */

static void test_source_records(void)
{
    char digest[65];
    const char *code = "show('hello')";
    jv_sha256_text(code, strlen(code), digest);
    app_source_t src = {digest, "[\"Test\"]", code}, out = {0};

    /* Write the previous firmware's exact on-disk format, independently of import. */
    char record[128];
    int n = snprintf(record, sizeof record, "%s%c%s%c%s", digest, 0, src.title_json, 0, code);
    CHECK(app_data_store_save("lua-05", record, n), "prepare legacy record");
    CHECK(app_source_read(5, &out) && !strcmp(out.code, code) &&
          !strcmp(out.title_json, src.title_json), "preserve existing app");
    app_source_release(&out);
    CHECK(!app_source_import(0, &src, &out) && !app_source_import(65, &src, &out),
          "only writable app slots are eligible");
    CHECK(app_source_import(64, &src, &out) && !strcmp(out.id, digest), "verified import");
    app_source_release(&out);
    CHECK(app_source_import(64, &src, &out), "repeat import is harmless");
    app_source_release(&out);
    src.title_json = "[\"Different\"]";
    CHECK(!app_source_import(64, &src, &out), "refuse replacement");
    record[n-1] ^= 1; /* intact outer CRC, invalid source hash */
    CHECK(app_data_store_save("lua-06", record, n) && !app_source_read(6, &out) &&
          !app_source_missing(6) && !app_source_import(6, &src, &out), "preserve damaged slot");
    CHECK(app_source_delete(5) && app_source_missing(5) && app_source_read(64, &out) &&
          !strcmp(out.title_json, "[\"Test\"]"), "delete only the requested slot");
    app_source_release(&out);

    static char full[KABI_LIMIT_SCRIPT_CODE + 2];
    memset(full, 'x', KABI_LIMIT_SCRIPT_CODE);
    jv_sha256_text(full, KABI_LIMIT_SCRIPT_CODE, digest);
    src.code = full;
    CHECK(app_source_import(1, &src, &out) && !strcmp(full, out.code),
          "Inbox record fits maximum source plus title and digest");
    app_source_release(&out);
    full[KABI_LIMIT_SCRIPT_CODE] = 'x';
    jv_sha256_text(full, KABI_LIMIT_SCRIPT_CODE + 1, digest);
    CHECK(!app_source_import(2, &src, &out) && app_source_missing(2), "oversized import leaves slot vacant");
    CHECK(app_source_delete(1), "remove test import");
}

int main(int argc, char **argv)
{
    if (argc==2) {
        present=strcmp(argv[1],"absent")!=0;
        mount_failure=true;
        return app_data_store_open() || app_data_store_unavailable()!=present;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    snprintf(g_dir, sizeof g_dir, "/tmp/ads_test_%d", (int)getpid());
    CHECK(app_data_store_open() && strstr(app_data_store_dir(), "helmet_ear_voice"), "open: %s", app_data_store_dir());
    char *d;
    size_t n;
    CHECK(!app_data_store_load("script.lua", &d, &n), "nothing yet");

    /* Catalog decisions need a temporary name within the 64-character FAT limit. */
    char id[65], staging[65];
    memset(id, '8', 64);
    id[64] = 0;
    strcpy(staging, id);
    staging[0] = 'o';
    CHECK(app_data_store_save(id, "\2", 1), "move to Trash");
    CHECK(rename(path(id), path(staging)) == 0, "simulate interrupted rename");
    CHECK(app_data_store_load(id, &d, &n) && n == 1 && d[0] == 2, "recover Trash choice");
    free(d);
    struct rlimit limit, small;
    if (getrlimit(RLIMIT_FSIZE, &limit)) return 1;
    small = limit;
    small.rlim_cur = 1;
    void (*old_handler)(int) = signal(SIGXFSZ, SIG_IGN);
    if (setrlimit(RLIMIT_FSIZE, &small)) return 1;
    bool saved = app_data_store_save(id, "\1", 1);
    if (setrlimit(RLIMIT_FSIZE, &limit)) return 1;
    signal(SIGXFSZ, old_handler);
    CHECK(!saved && app_data_store_load(id, &d, &n) && n == 1 && d[0] == 2,
          "failed retry preserves recovered choice");
    if (!saved) free(d);
    CHECK(app_data_store_save(id, "\1", 1), "restore to Kept");
    CHECK(app_data_store_load(id, &d, &n) && n == 1 && d[0] == 1, "read restored choice");
    free(d);
    CHECK(app_data_store_save(id, NULL, 0), "clean up test record");

    static char big[KABI_LIMIT_SCRIPT_CODE];
    for (size_t i = 0; i < sizeof big; i++) big[i] = (char)('a' + i % 26);
    unsigned before = psram_allocations;
    psram_limit = 0;
    CHECK(app_data_store_save("script.lua", big, sizeof big) && g_window_open == 0 && g_window >= 200 + (int)sizeof big / 64,
          "save maximum-size source inside the touch window (%d ms)", g_window);
    CHECK(psram_allocations == before, "save verification uses fixed memory");
    CHECK(!app_data_store_load("script.lua", &d, &n) && !d && !n,
          "PSRAM exhaustion cannot spill the source into internal RAM");
    psram_limit = SIZE_MAX;
    CHECK(app_data_store_load("script.lua", &d, &n) && n == sizeof big && !memcmp(d, big, n) && d[n] == 0, "load it back");
    free(d);
    CHECK(access(path("script.lua.new"), F_OK) != 0, "no .new left");

    /* A restart before unlink leaves a committed app beside a valid but
       uncommitted update. Only the smaller update fits in PSRAM here. */
    CHECK(app_data_store_save("candidate", "return 2", 8) &&
          rename(path("candidate"), path("script.lua.new")) == 0, "stage a smaller update");
    psram_limit = 9;
    CHECK(!app_data_store_load("script.lua", &d, &n) && !d && !n,
          "memory pressure must never select the uncommitted update");
    free(d);
    psram_limit = SIZE_MAX;
    CHECK(app_data_store_load("script.lua", &d, &n) && n == sizeof big && !memcmp(d, big, n),
          "retry reads the original committed source after memory recovers");
    free(d);

    /* replaced */
    CHECK(app_data_store_save("script.lua", "print(1)", 8), "replace");
    CHECK(app_data_store_load("script.lua", &d, &n) && n == 8 && !strcmp(d, "print(1)"), "the new one");
    free(d);

    /* a restart between unlink and rename: only the complete .new is there */
    rename(path("script.lua"), path("script.lua.new"));
    CHECK(app_data_store_load("script.lua", &d, &n) && !strcmp(d, "print(1)"), "taken from .new");
    free(d);
    CHECK(app_data_store_save("script.lua", "print(2)", 8) && access(path("script.lua.new"), F_OK) != 0, "and replaced cleanly");

    /* damage: a flipped byte, a truncated file, a file without the header */
    FILE *f = fopen(path("script.lua"), "r+b");
    fseek(f, 14, SEEK_SET);
    fputc('X', f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a flipped byte is caught (CRC)");
    app_data_store_save("script.lua", "print(3)", 8);
    CHECK(truncate(path("script.lua"), 15) == 0, "truncate");
    CHECK(!app_data_store_load("script.lua", &d, &n), "a truncated file is caught");
    f = fopen(path("script.lua"), "wb");
    fputs("print(4)", f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a file without the header is not taken");
    /* a partial first-ever write (.new only, damaged) */
    unlink(path("script.lua"));
    f = fopen(path("script.lua.new"), "wb");
    fputs("ADS1\x40", f);
    fclose(f);
    CHECK(!app_data_store_load("script.lua", &d, &n), "a partial .new is not taken");

    CHECK(!app_data_store_missing("script.lua"), "damaged staging path is not absent");
    CHECK(app_data_store_delete("script.lua") && app_data_store_missing("script.lua"),
          "delete verifies damaged recovery copy is gone");
    CHECK(!app_data_store_delete("../x"),"delete rejects paths outside app directory");
    /* removal, names */
    app_data_store_save("script.lua", "x", 1);
    CHECK(app_data_store_save("script.lua", NULL, 0) && access(path("script.lua"), F_OK) != 0
          && access(path("script.lua.new"), F_OK) != 0 && !app_data_store_load("script.lua", &d, &n), "remove");
    CHECK(app_data_store_save("script.lua", NULL, 0), "removing nothing is fine");
    CHECK(!app_data_store_save("../x", "y", 1) && !app_data_store_save("", "y", 1), "no paths out of the directory");

    test_source_records();
    char cmd[300];
    snprintf(cmd, sizeof cmd, "rm -rf '%s'", g_dir);
    if (system(cmd) != 0) printf("could not remove %s\n", g_dir);
    printf("app_data_store: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
