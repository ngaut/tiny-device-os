#pragma once
#include "jv_port.h"

/* Draw an app's first screen into screen (360 x 360, RGB565) in a sandbox; false if it drew nothing. */
typedef bool (*app_render_fn)(const char *code, uint16_t *screen);
/* A tile icon is ready (or could not be made): the shell draws its tiles again. */
typedef void (*app_ready_fn)(void);

void app_preview_init(jv_mutex_t *lock, size_t stack, app_render_fn render, app_ready_fn ready);
/* All calls below require the Lua mutex. */
void app_preview_forget(int slot);
void app_preview_reset(void);
/* The slot's tile icon (ICON x ICON): its revision and pixels, or 0 while there is none (a request
   starts the sandbox on its own task; app_ready_fn tells when it is done). */
uint32_t app_preview_icon(int slot, const char *code, const uint16_t **pixels);
/* Draw code's first screen now, for the shell's preview: its revision, 0 if it drew nothing. */
uint32_t app_preview_show(const char *code);
/* The last preview shown: its revision and its pixels (360 x 360), or 0. */
uint32_t app_preview_screen(const uint16_t **pixels);
