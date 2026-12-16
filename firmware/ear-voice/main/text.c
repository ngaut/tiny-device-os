/* See text.h. SPDX-License-Identifier: Apache-2.0 */
#include "text.h"

#include <math.h>
#include <string.h>

#include "fonts/lvgl.h"
#include "badge_raster.h"

LV_FONT_DECLARE(si_yuan_black_icon_16);    /* ASCII and ~180 characters */
LV_FONT_DECLARE(badge_zh16);               /* Unicode cmap of Noto Sans CJK (tools/gen_zh16.py) */
LV_FONT_DECLARE(lv_font_montserrat_32);    /* ASCII, large */

/* (named in the fonts' descriptors; never called: text_glyph reads the descriptors itself) */
bool lv_font_get_glyph_dsc_fmt_txt(const lv_font_t *font, void *dsc_out, uint32_t letter, uint32_t letter_next)
{
    return false;
}
const uint8_t *lv_font_get_bitmap_fmt_txt(const lv_font_t *font, uint32_t letter) { return NULL; }

typedef struct {
    const lv_font_fmt_txt_glyph_dsc_t *g;
    const uint8_t *bitmap;
} glyph_t;

static uint32_t glyph_id(const lv_font_fmt_txt_dsc_t *d, uint32_t cp)
{
    for (int i = 0; i < d->cmap_num; i++) {
        const lv_font_fmt_txt_cmap_t *c = &d->cmaps[i];
        if (cp < c->range_start) continue;
        uint32_t rcp = cp - c->range_start;
        if (rcp >= c->range_length) continue;
        if (c->type == LV_FONT_FMT_TXT_CMAP_FORMAT0_TINY) return c->glyph_id_start + rcp;
        if (c->type == LV_FONT_FMT_TXT_CMAP_FORMAT0_FULL && c->glyph_id_ofs_list)
            return c->glyph_id_start + ((const uint8_t *)c->glyph_id_ofs_list)[rcp];
        if ((c->type == LV_FONT_FMT_TXT_CMAP_SPARSE_TINY || c->type == LV_FONT_FMT_TXT_CMAP_SPARSE_FULL) && c->unicode_list) {
            int lo = 0, hi = c->list_length - 1;
            while (lo <= hi) {
                int mid = (lo + hi) / 2;
                if (c->unicode_list[mid] == rcp) {
                    uint32_t offset=c->type == LV_FONT_FMT_TXT_CMAP_SPARSE_TINY ? (uint32_t)mid
                        : ((const uint16_t *)c->glyph_id_ofs_list)[mid];
                    return c->glyph_id_start + offset;
                }
                if (c->unicode_list[mid] < rcp) lo = mid + 1;
                else hi = mid - 1;
            }
        }
    }
    return 0;
}

static bool text_glyph(const lv_font_t *f, uint32_t cp, glyph_t *out)
{
    const lv_font_fmt_txt_dsc_t *d = f->dsc;
    uint32_t id = glyph_id(d, cp);
    if (!id) return false;
    out->g = &d->glyph_dsc[id];
    out->bitmap = d->glyph_bitmap + out->g->bitmap_index;
    return true;
}

static uint32_t next_cp(const char *t, size_t *i)       /* UTF-8; a bad byte is itself */
{
    const uint8_t *s = (const uint8_t *)t + *i;
    uint32_t c = s[0];
    int n = c >= 0xf0 ? 3 : c >= 0xe0 ? 2 : c >= 0xc0 ? 1 : 0;
    if (n) {
        uint32_t v = c & (0x3f >> n);
        for (int k = 1; k <= n; k++) {
            if ((s[k] & 0xc0) != 0x80) {
                n = 0;
                v = c;
                break;
            }
            v = v << 6 | (s[k] & 0x3f);
        }
        c = v;
    }
    *i += (size_t)n + 1;
    return c;
}

static const lv_font_t *const CHAIN16[] = {&si_yuan_black_icon_16, &badge_zh16, NULL};
static const lv_font_t *const CHAIN32[] = {&lv_font_montserrat_32, &si_yuan_black_icon_16, &badge_zh16, NULL};

static const lv_font_t *find_glyph(uint32_t cp, int size, glyph_t *out)
{
    const lv_font_t *const *chain=size<=24 ? CHAIN16 : CHAIN32;
    for (int n=0;chain[n];n++) if (text_glyph(chain[n],cp,out)) return chain[n];
    return NULL;
}

static int font_size(const lv_font_t *font) { return font==&lv_font_montserrat_32 ? 32 : 16; }

static inline uint16_t blend565(uint16_t bg, uint16_t fg, unsigned a)   /* a: 0..255 */
{
    a += a >> 7;                                   /* 0..256, so the blend is a shift */
    const unsigned na = 256 - a;
    unsigned r = ((fg >> 11) * a + (bg >> 11) * na) >> 8;
    unsigned g = (((fg >> 5) & 63) * a + ((bg >> 5) & 63) * na) >> 8;
    unsigned b = ((fg & 31) * a + (bg & 31) * na) >> 8;
    return (uint16_t)(r << 11 | g << 5 | b);
}

/* A glyph's coverage at (gx, gy) of its box, 0..255 (0 outside it). */
static inline unsigned coverage(const glyph_t *g, int gx, int gy)
{
    if (gx < 0 || gy < 0 || gx >= g->g->box_w || gy >= g->g->box_h) return 0;
    int k = gy * g->g->box_w + gx;
    return (unsigned)((k & 1) ? g->bitmap[k >> 1] & 15 : g->bitmap[k >> 1] >> 4) * 17;
}

/* Where text goes: a buffer `stride` pixels wide, drawn only inside x0..x1, y0..y1 (exclusive). */
typedef struct { uint16_t *fb; int stride, x0, y0, x1, y1; } target_t;

static inline void plot(const target_t *t, int px, int py, uint16_t c, unsigned a)
{
    if (!a || px < t->x0 || py < t->y0 || px >= t->x1 || py >= t->y1) return;
    uint16_t *p = t->fb + py * t->stride + px;
    if (a >= 255) *p = c;
    else if (*p == BADGE_KEY565) { if (a >= 128) *p = c; }   /* (over the shell's see-through key: no fringe) */
    else *p = blend565(*p, c, a);
}

/* Bilinear samples of glyph g scaled by k: row r, columns q0 .. q0+n-1 of its alpha map (0..255).
   In 16.16 fixed point, output pixel q samples (q + 0.5) / k - 0.5, offset by BIAS source pixels so
   the shifts floor left of the glyph too. */
enum { BIAS = 64 };
static void sample(const glyph_t *g, float k, int r, int q0, int n, uint8_t *out)
{
    const int bw = g->g->box_w, bh = g->g->box_h;
    const int32_t step = (int32_t)(65536.0f / k + 0.5f);
    const int32_t origin = (int32_t)((0.5f / k - 0.5f + BIAS) * 65536.0f);
    const int32_t sy = origin + r * step;
    const int iy = (sy >> 16) - BIAS;
    const unsigned fy = (sy >> 8) & 255;
    int32_t sx = origin + q0 * step;
    for (int q = 0; q < n; q++, sx += step) {
        const int ix = (sx >> 16) - BIAS;
        unsigned a = 0;
        if (ix + 1 >= 0 && ix < bw && iy + 1 >= 0 && iy < bh) {
            const unsigned fx = (sx >> 8) & 255;
            const uint32_t top = coverage(g, ix, iy) * (256 - fx) + coverage(g, ix + 1, iy) * fx,
                           bottom = coverage(g, ix, iy + 1) * (256 - fx) + coverage(g, ix + 1, iy + 1) * fx;
            a = (top * (256 - fy) + bottom * fy + 32768) >> 16;
        }
        out[q] = (uint8_t)a;
    }
}

static void blit(const target_t *t, int x, int y, const uint8_t *alpha, int n, uint16_t c)
{
    if (y < t->y0 || y >= t->y1) return;
    for (int q = 0; q < n; q++) plot(t, x + q, y, c, alpha[q]);
}

/* Scaled glyphs are sampled once and kept in slow memory (PSRAM on the badge): drawing a kept one
   costs what an unscaled glyph does. Direct-mapped by (glyph, size); a glyph over GLYPH_BYTES is
   sampled as it is drawn. text_init() turns the cache on. */
enum { GLYPH_SLOTS = 192, GLYPH_BYTES = 6 * 1024 };
typedef struct {
    const lv_font_fmt_txt_glyph_dsc_t *g;
    uint16_t size;
    uint8_t *alpha;
} cached_glyph_t;
static cached_glyph_t *s_glyphs;
static void *(*s_alloc)(void *, size_t);
static void (*s_lock)(void), (*s_unlock)(void);

void text_init(void *(*realloc_slow)(void *, size_t), void (*lock)(void), void (*unlock)(void))
{
    cached_glyph_t *slots = realloc_slow(NULL, GLYPH_SLOTS * sizeof *slots);
    if (!slots) return;
    memset(slots, 0, GLYPH_SLOTS * sizeof *slots);
    s_alloc = realloc_slow, s_lock = lock, s_unlock = unlock;
    s_glyphs = slots;
}

/* The ow x oh alpha map of glyph g at size, sampled now if not kept; NULL: no memory. Under s_lock. */
static const uint8_t *kept_glyph(const glyph_t *g, float k, int size, int ow, int oh)
{
    const unsigned slot = (unsigned)(((uintptr_t)g->g >> 2) * 2654435761u + (unsigned)size * 40503u) % GLYPH_SLOTS;
    cached_glyph_t *e = &s_glyphs[slot];
    if (e->g == g->g && e->size == size) return e->alpha;
    uint8_t *alpha = s_alloc(e->alpha, (size_t)ow * oh);
    if (!alpha) return NULL;
    for (int r = 0; r < oh; r++) sample(g, k, r, 0, ow, alpha + r * ow);
    *e = (cached_glyph_t){g->g, (uint16_t)size, alpha};
    return alpha;
}

/* Glyph g scaled by k, its top-left at the whole pixel (x0, y0). */
static void draw_scaled(const target_t *t, int x0, int y0, const glyph_t *g, float k, int size, uint16_t c)
{
    const int ow = (int)ceilf(g->g->box_w * k) + 1, oh = (int)ceilf(g->g->box_h * k) + 1;
    if (s_glyphs && ow * oh <= GLYPH_BYTES) {
        s_lock();
        const uint8_t *alpha = kept_glyph(g, k, size, ow, oh);
        for (int r = 0; alpha && r < oh; r++) blit(t, x0, y0 + r, alpha + r * ow, ow, c);
        s_unlock();
        if (alpha) return;
    }
    uint8_t span[64];
    for (int r = 0; r < oh; r++) {
        if (y0 + r < t->y0 || y0 + r >= t->y1) continue;
        for (int q0 = 0; q0 < ow; q0 += (int)sizeof span) {
            const int n = ow - q0 < (int)sizeof span ? ow - q0 : (int)sizeof span;
            sample(g, k, r, q0, n, span);
            blit(t, x0 + q0, y0 + r, span, n, c);
        }
    }
}

int text_draw(uint16_t *fb, int stride, const int clip[4], int x, int y, const char *t, uint32_t rgb, int size)
{
    const target_t to = fb ? (target_t){fb, stride, clip[0], clip[1], clip[2], clip[3]} : (target_t){0};
    if (size < 8) size = 8;
    /* the nearest font (16 or 32 px), scaled by k when the size is another: blended, not blocky */
    int base = size <= 24 ? 16 : 32;
    const lv_font_t *const *chain = base == 32 ? CHAIN32 : CHAIN16;
    const lv_font_t *f = chain[0];                  /* the line's metrics: the first font's */
    const float baseline=(float)(f->line_height-f->base_line)*size/base;
    uint16_t c = (uint16_t)(((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 0x001f));
    float pen = 0;
    size_t i = 0;
    while (t[i]) {
        uint32_t cp = next_cp(t, &i);
        glyph_t g;
        const lv_font_t *selected=find_glyph(cp,size,&g);
        /* Missing text must not vanish or collapse the positions after it.
           Keep text_has honest; only drawing uses a visible replacement. */
        if (!selected) selected=find_glyph(0x25a1,size,&g);
        if (!selected) selected=find_glyph('?',size,&g);
        if (!selected) { pen+=size; continue; }
        const float k=(float)size/font_size(selected);
        const bool scaled=size!=font_size(selected);
        int bw = g.g->box_w, bh = g.g->box_h;
        if (fb && bw) {
            float top=baseline-(bh+g.g->ofs_y)*k;
            if (!scaled) {
                int gx = x + (int)pen + g.g->ofs_x, gy = y + (int)top;
                for (int r = 0; r < bh; r++)
                    for (int q = 0; q < bw; q++) plot(&to, gx + q, gy + r, c, coverage(&g, q, r));
            } else
                draw_scaled(&to, (int)floorf(x + pen + g.g->ofs_x * k + 0.5f), (int)floorf(y + top + 0.5f),
                            &g, k, size, c);
        }
        pen += (g.g->adv_w / 16.0f) * k;
    }
    return (int)(pen + 0.5f);
}

bool text_has(const char *t, int size)
{
    size_t i = 0;
    while (t[i]) {
        uint32_t cp = next_cp(t, &i);
        if (cp < 0x20) continue;
        glyph_t g;
        if (!find_glyph(cp,size,&g)) return false;
    }
    return true;
}

int text_square(uint16_t *fb, const int clip[4], int x, int y, const char *t, uint32_t rgb, int size)
{
    return text_draw(fb, 360, clip, x, y, t, rgb, size);
}
