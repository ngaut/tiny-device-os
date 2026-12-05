/* Text into an RGB565 buffer: the kernel's only drawing of its own (gfx.text, and safe mode). Fonts:
   16 px (ASCII, platform UI characters, then the Unicode cmap of Noto Sans CJK) and 32 px
   (Montserrat, falling back to the 16 px chain with correct scaling), 4 bits a pixel, no LVGL.
   SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

/* UTF-8 text into fb (w x h), its top-left at x, y; size in pixels (8 and up: the 16 or 32 px font,
   scaled smoothly for other sizes); returns its width in pixels (fb NULL: only measures).
   Unsupported characters draw a visible replacement with nonzero advance. */
int text_draw(uint16_t *fb, int w, int h, int x, int y, const char *t, uint32_t rgb, int size);
/* Every letter of t is in that size's fonts. */
bool text_has(const char *t, int size);
/* text_draw on a 360 x 360 layer: the scripts' gfx.text (script_set_text). */
int text_square(uint16_t *fb, int x, int y, const char *t, uint32_t rgb, int size);
