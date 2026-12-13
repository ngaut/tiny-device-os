/* Keep the preview sandbox off the input path: tile icons are drawn on their own task. */
#include "app_preview.h"
#include "app_catalog.h"
#include "thumbnail.h"
#include <stdlib.h>
#include <string.h>

static jv_mutex_t *vm_lock;
static jv_event_t *wanted;
static app_render_fn render;
static app_ready_fn ready;
static uint32_t revision;                       /* every picture made gets the next */
static struct {
    uint16_t *pixels;
    uint32_t rev;
    bool attempted;
} icons[APP_LOCAL_LIMIT + 1];
static struct {
    uint16_t *pixels;
    uint32_t rev;
} shown;

/* One outstanding request bounds memory. The source is a private copy, so
   deleting an app never waits for the sandbox. Invalidation discards late results. */
static struct {
    int slot;
    char *code;
    bool obsolete;
} job;

static uint16_t *make_icon(const char *code)
{
    uint16_t *screen = jv_alloc_big(360 * 360 * sizeof *screen);
    uint16_t *pixels = screen ? jv_alloc_big(ICON * ICON * sizeof *pixels) : NULL;
    if (pixels && render(code, screen)) icon_scale(screen, pixels);
    else { free(pixels); pixels = NULL; }
    free(screen);
    return pixels;
}

static void preview_worker(void *arg)
{
    (void)arg;
    for (;;) {
        jv_event_wait(wanted, 60000);
        jv_lock(vm_lock);
        int slot = job.slot;
        char *code = job.code;
        jv_unlock(vm_lock);
        if (!slot) continue;

        uint16_t *pixels = make_icon(code);
        free(code);
        jv_lock(vm_lock);
        if (!job.obsolete && !icons[slot].pixels) {
            if (!pixels) jv_log("catalog: preview unavailable for slot %d", slot);
            icons[slot].pixels = pixels;
            icons[slot].rev = pixels ? ++revision : 0;
            icons[slot].attempted = true;
        } else
            free(pixels);
        job.code = NULL;
        job.slot = 0;
        jv_unlock(vm_lock);
        if (ready) ready();
    }
}

void app_preview_init(jv_mutex_t *lock, size_t stack, app_render_fn renderer, app_ready_fn done)
{
    vm_lock = lock;
    render = renderer;
    ready = done;
    wanted = jv_event_new();
    if (!wanted || !jv_thread_start("previews", preview_worker, NULL, stack)) {
        wanted = NULL;
        jv_log("catalog: previews unavailable");
    }
}

void app_preview_forget(int slot)
{
    if (job.slot == slot) job.obsolete = true;
    free(icons[slot].pixels);
    icons[slot].pixels = NULL;
    icons[slot].rev = 0;
    icons[slot].attempted = false;
}

void app_preview_reset(void)
{
    /* Libraries can change the rendered image even when the app is unchanged. */
    for (int i = 1; i <= APP_LOCAL_LIMIT; ++i)
        app_preview_forget(i);
}

uint32_t app_preview_icon(int slot, const char *code, const uint16_t **pixels)
{
    if (slot < 1 || slot > APP_LOCAL_LIMIT) return 0;
    if (icons[slot].pixels) {
        *pixels = icons[slot].pixels;
        return icons[slot].rev;
    }
    /* A monogram stays when the sandbox cannot produce an icon. */
    if (icons[slot].attempted || !wanted || job.slot || !code) return 0;
    size_t n = strlen(code) + 1;
    job.code = jv_alloc_big(n);
    if (!job.code) return 0;
    memcpy(job.code, code, n);
    job.obsolete = false;
    job.slot = slot;
    jv_event_set(wanted);
    return 0;
}

uint32_t app_preview_show(const char *code)
{
    if (!shown.pixels) shown.pixels = jv_alloc_big(360 * 360 * sizeof *shown.pixels);
    if (!shown.pixels || !code || !render(code, shown.pixels)) return shown.rev = 0;
    return shown.rev = ++revision;
}

uint32_t app_preview_screen(const uint16_t **pixels)
{
    *pixels = shown.pixels;
    return shown.rev;
}
