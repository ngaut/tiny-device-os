/* A slot can be reused while its previous source is still rendering: the late picture is discarded. */
#include "app_preview.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>

static jv_event_t *started, *resume;
static atomic_int ready_calls;

static bool render(const char *code, uint16_t *screen)
{
    if (*code == 'A') {
        jv_event_set(started);
        jv_event_wait(resume, 2000);
    }
    for (int i = 0; i < 360 * 360; i++) screen[i] = i < 360 ? 0 : (uint16_t)*code;   /* a plain top row */
    return true;
}

static void ready(void) { ready_calls++; }

int main(void)
{
    jv_mutex_t *lock = jv_mutex_new();
    started = jv_event_new();
    resume = jv_event_new();
    app_preview_init(lock, 96 * 1024, render, ready);
    const uint16_t *pixels = NULL;

    jv_lock(lock);
    assert(!app_preview_icon(5, "A", &pixels));
    jv_unlock(lock);
    jv_event_wait(started, 2000);
    jv_lock(lock);
    app_preview_forget(5);
    assert(!app_preview_icon(5, "B", &pixels));           /* one job at a time: not yet */
    jv_unlock(lock);
    jv_event_set(resume);

    uint32_t rev = 0;
    for (int i = 0; !rev && i < 1000; ++i) {
        jv_sleep_ms(2);
        jv_lock(lock);
        rev = app_preview_icon(5, "B", &pixels);
        jv_unlock(lock);
    }
    assert(rev && pixels && pixels[30 * 58 + 30] == 'B' && ready_calls >= 2);
    jv_lock(lock);
    app_preview_reset();
    assert(!app_preview_icon(5, NULL, &pixels));
    jv_unlock(lock);
    puts("Preview icons: a late picture for a reused slot is discarded; a reload forgets them.");
    return 0;
}
