/* A slot can be reused while its previous source is still rendering. */
#include "app_preview.h"
#include <assert.h>
#include <stdio.h>

static jv_event_t *started, *resume;
static uint16_t displayed;

static bool render(const char *code, uint16_t *pixels)
{
    if (*code == 'A') {
        jv_event_set(started);
        jv_event_wait(resume, 2000);
    }
    pixels[0] = *code;
    return true;
}

static void paint(const uint16_t *pixels, int tile, bool marked)
{
    assert(tile == 0 && !marked);
    displayed = pixels[0];
}

int main(void)
{
    jv_mutex_t *lock = jv_mutex_new();
    started = jv_event_new();
    resume = jv_event_new();
    app_preview_init(lock, 96 * 1024, render, paint);

    jv_lock(lock);
    assert(!app_preview_tile(5, "A", 0, false));
    jv_unlock(lock);
    jv_event_wait(started, 2000);
    jv_lock(lock);
    app_preview_forget(5);
    assert(!app_preview_tile(5, "B", 0, false));
    jv_unlock(lock);
    jv_event_set(resume);

    for (int i = 0; !displayed && i < 1000; ++i) {
        jv_sleep_ms(2);
        jv_lock(lock);
        app_preview_tile(5, "B", 0, false);
        jv_unlock(lock);
    }
    assert(displayed == 'B');
    jv_lock(lock);
    app_preview_reset();
    assert(!app_preview_cached(5, 0, false));
    jv_unlock(lock);
    puts("Preview cache discarded the old image after slot reuse and library reload.");
    return 0;
}
