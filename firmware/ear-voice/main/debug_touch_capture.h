/* Single opt-in physical touch session. Caller serializes command and input access. */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define TOUCH_HISTORY 96
#define TOUCH_LEASE_MS 12000
enum touch_capture_phase { TOUCH_UP, TOUCH_DOWN, TOUCH_MOVE, TOUCH_CANCEL };
typedef struct { uint32_t ms; int16_t x, y; uint8_t phase; } touch_sample_t;
typedef struct {
    uint32_t session, renewed, started, total;
    bool contact;
    touch_sample_t samples[TOUCH_HISTORY];
} touch_capture_t;
typedef struct {
    uint32_t first, total, lost;
    size_t count;
    touch_sample_t samples[TOUCH_HISTORY];
} touch_batch_t;

static inline void touch_expire(touch_capture_t *s, uint32_t now)
{
    if (s->session && now-s->renewed >= TOUCH_LEASE_MS) *s=(touch_capture_t){0};
}

static inline void touch_append(touch_capture_t *s, uint32_t now, unsigned phase, int x, int y)
{
    touch_expire(s,now);
    if (!s->session || (phase!=TOUCH_DOWN && !s->contact)) return;
    s->contact=phase==TOUCH_DOWN || phase==TOUCH_MOVE;
    s->samples[s->total++ % TOUCH_HISTORY]=(touch_sample_t){now-s->started,x,y,phase};
}

static inline const char *touch_batch(touch_capture_t *s, uint32_t now, const char *action,
                                      uint32_t id, uint32_t after, touch_batch_t *b)
{
    touch_expire(s,now);
    if (!strcmp(action,"start")) {
        if (s->session && s->session!=id) return "recorder busy";
        if (!s->session) { s->session=id; s->started=now; }
    } else if (strcmp(action,"read") && strcmp(action,"stop")) return "invalid capture action";
    if (!id || id!=s->session || after>s->total) return "recording ended";
    s->renewed=now;
    uint32_t oldest=s->total>TOUCH_HISTORY ? s->total-TOUCH_HISTORY : 0;
    uint32_t offset=after<oldest ? oldest : after;
    b->first=offset+1; b->total=s->total; b->lost=offset-after; b->count=s->total-offset;
    for (size_t i=0;i<b->count;i++) b->samples[i]=s->samples[(offset+i)%TOUCH_HISTORY];
    if (!strcmp(action,"stop")) *s=(touch_capture_t){0};
    return NULL;
}
