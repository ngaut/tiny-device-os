#pragma once
#include "jv_port.h"

/* render with a null buffer paints a full preview on the shell task.
   Otherwise it must render into the supplied icon without touching the UI. */
typedef bool (*app_render_fn)(const char *code, uint16_t *pixels);
typedef void (*app_paint_fn)(const uint16_t *pixels, int tile, bool marked);

void app_preview_init(jv_mutex_t *lock, size_t stack, app_render_fn render, app_paint_fn paint);
/* All calls below require the Lua mutex. */
void app_preview_forget(int slot);
void app_preview_reset(void);
bool app_preview_show(const char *code);
bool app_preview_cached(int slot, int tile, bool marked);
/* False while the worker result is pending. Never runs the sandbox inline. */
bool app_preview_tile(int slot, const char *code, int tile, bool marked);
