/* See text.h. SPDX-License-Identifier: Apache-2.0 */
#include "text.h"

#include <math.h>
#include <string.h>

#include "fonts/lvgl.h"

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
    unsigned r = ((fg >> 11) * a + (bg >> 11) * (255 - a)) / 255;
    unsigned g = (((fg >> 5) & 63) * a + ((bg >> 5) & 63) * (255 - a)) / 255;
    unsigned b = ((fg & 31) * a + (bg & 31) * (255 - a)) / 255;
    return (uint16_t)(r << 11 | g << 5 | b);
}

/* A glyph's coverage at (gx, gy) of its box, 0..255 (0 outside it). */
static inline unsigned coverage(const glyph_t *g, int gx, int gy)
{
    if (gx < 0 || gy < 0 || gx >= g->g->box_w || gy >= g->g->box_h) return 0;
    int k = gy * g->g->box_w + gx;
    return (unsigned)((k & 1) ? g->bitmap[k >> 1] & 15 : g->bitmap[k >> 1] >> 4) * 17;
}

static inline void plot(uint16_t *fb, int w, int h, int px, int py, uint16_t c, unsigned a)
{
    if (!a || px < 0 || py < 0 || px >= w || py >= h) return;
    fb[py * w + px] = a >= 255 ? c : blend565(fb[py * w + px], c, a);
}

int text_draw(uint16_t *fb, int w, int h, int x, int y, const char *t, uint32_t rgb, int size)
{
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
                    for (int q = 0; q < bw; q++) plot(fb, w, h, gx + q, gy + r, c, coverage(&g, q, r));
            } else {
                float ox = x + pen + g.g->ofs_x * k, oy = y + top;
                int x0 = (int)floorf(ox), y0 = (int)floorf(oy);
                int ow = (int)ceilf(bw * k) + 1, oh = (int)ceilf(bh * k) + 1;
                for (int r = 0; r < oh; r++) {
                    float sy = (y0 + r + 0.5f - oy) / k - 0.5f;
                    int iy = (int)floorf(sy);
                    float fy = sy - iy;
                    for (int q = 0; q < ow; q++) {
                        float sx = (x0 + q + 0.5f - ox) / k - 0.5f;
                        int ix = (int)floorf(sx);
                        float fx = sx - ix;
                        float a = coverage(&g, ix, iy) * (1 - fx) * (1 - fy) + coverage(&g, ix + 1, iy) * fx * (1 - fy)
                                  + coverage(&g, ix, iy + 1) * (1 - fx) * fy + coverage(&g, ix + 1, iy + 1) * fx * fy;
                        plot(fb, w, h, x0 + q, y0 + r, c, (unsigned)(a + 0.5f));
                    }
                }
            }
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

int text_square(uint16_t *fb, int x, int y, const char *t, uint32_t rgb, int size)
{
    return text_draw(fb, 360, 360, x, y, t, rgb, size);
}
