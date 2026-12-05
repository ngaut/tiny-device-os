/* Keep the preview sandbox off the input path. Only the Lua task paints tiles. */
#include "app_preview.h"
#include "app_catalog.h"
#include "thumbnail.h"
#include <stdlib.h>
#include <string.h>

static jv_mutex_t *vm_lock;
static jv_event_t *ready;
static app_render_fn render;
static app_paint_fn paint;
static struct {
    uint16_t *pixels;
    bool attempted;
} icons[APP_SAVED_SLOT + 1];

/* One outstanding request bounds memory. The source is a private copy, so
   deleting an app never waits for the sandbox. Invalidation discards late results. */
static struct {
    int slot;
    char *code;
    bool obsolete;
} job;

static uint16_t *make_icon(const char *code)
{
    uint16_t *pixels = jv_alloc_big(ICON * ICON * sizeof *pixels);
    if (pixels && !render(code, pixels)) {
        free(pixels);
        return NULL;
    }
    return pixels;
}

static void preview_worker(void *arg)
{
    (void)arg;
    for (;;) {
        jv_event_wait(ready, 60000);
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
            icons[slot].attempted = true;
        } else
            free(pixels);
        job.code = NULL;
        job.slot = 0;
        jv_unlock(vm_lock);
    }
}

void app_preview_init(jv_mutex_t *lock, size_t stack, app_render_fn renderer, app_paint_fn painter)
{
    vm_lock = lock;
    render = renderer;
    paint = painter;
    ready = jv_event_new();
    if (!ready || !jv_thread_start("previews", preview_worker, NULL, stack)) {
        ready = NULL;
        jv_log("catalog: previews unavailable");
    }
}

void app_preview_forget(int slot)
{
    if (job.slot == slot) job.obsolete = true;
    free(icons[slot].pixels);
    icons[slot].pixels = NULL;
    icons[slot].attempted = false;
}

void app_preview_reset(void)
{
    /* Libraries can change the rendered image even when the app is unchanged. */
    for (int i = 1; i <= APP_SAVED_SLOT; ++i)
        app_preview_forget(i);
}

bool app_preview_show(const char *code) { return render(code, NULL); }

bool app_preview_cached(int slot, int tile, bool marked)
{
    if (!icons[slot].pixels) return false;
    paint(icons[slot].pixels, tile, marked);
    return true;
}

bool app_preview_tile(int slot, const char *code, int tile, bool marked)
{
    if (tile < 0 || tile >= 6 || app_preview_cached(slot, tile, marked)) return true;
    /* A monogram remains tappable if the sandbox cannot produce an icon. */
    if (icons[slot].attempted || !ready) return true;
    if (job.slot) return false;
    size_t n = strlen(code) + 1;
    job.code = jv_alloc_big(n);
    if (!job.code) return true;
    memcpy(job.code, code, n);
    job.obsolete = false;
    job.slot = slot;
    jv_event_set(ready);
    return false;
}
