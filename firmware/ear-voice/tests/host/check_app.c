/*
 * The badge's check, on a PC: an app tried on as Jarvis installs it (badge_scripts/DESIGN.md), with the
 * badge's kernel, fonts and system libraries (badge_scripts/lib). Prints "ok" or the flaw.
 *   check_app <app.lua>       exit 0 when it passes, 1 when the check refuses it, 2 on a usage error
 *   CHECK_SAMPLES=<file.lua>  the library 'samples': fetch's answers, as Jarvis sends them while it
 *                             tries an app on (a URL it lacks stops the check with ux-sample)
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "badge_script.h"
#include "kernel_abi.h"
#include "text.h"

static const char *const SYSTEM[] = KABI_SYSTEM_UI;
static char lib_dir[1024];

static uint32_t now_ms(void *u)
{
    (void)u;
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint32_t)(t.tv_sec * 1000 + t.tv_nsec / 1000000);
}
static void log_line(const char *line, void *u) { (void)u; fprintf(stderr, "%s\n", line); }
static bool trial(void *u) { (void)u; return true; }
static int text(uint16_t *fb, const int clip[4], int x, int y, const char *t, uint32_t rgb, int size, void *u)
{
    (void)u;
    return text_square(fb, clip, x, y, t, rgb, size);
}
static bool has(const char *t, int size, void *u) { (void)u; return text_has(t, size); }
static void present(const uint16_t *fb, const int (*rects)[4], int n, void *u) { (void)fb, (void)rects, (void)n, (void)u; }

static char *read_all(const char *path, size_t *len)
{
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    char *buf = malloc(256 * 1024);
    size_t n = buf ? fread(buf, 1, 256 * 1024 - 1, f) : 0;
    fclose(f);
    if (!buf) return NULL;
    buf[n] = 0;
    if (len) *len = n;
    return buf;
}

static char *lib(const char *name, size_t *len, bool *system, void *u)
{
    (void)u;
    *system = false;
    for (size_t i = 0; i < sizeof SYSTEM / sizeof *SYSTEM; i++) if (!strcmp(name, SYSTEM[i])) *system = true;
    char path[1200];
    /* What Jarvis sends before an install as the library 'samples' (fetch's real answers). */
    const char *samples = getenv("CHECK_SAMPLES");
    if (samples && !strcmp(name, "samples")) return read_all(samples, len);
    snprintf(path, sizeof path, "%s/%s.lua", lib_dir, name);
    return read_all(path, len);
}

int main(int argc, char **argv)
{
    if (argc != 2) { fprintf(stderr, "usage: check_app <app.lua>\n"); return 2; }
    const char *here = getenv("BADGE_LIB_DIR");
    snprintf(lib_dir, sizeof lib_dir, "%s", here ? here : LIB_DIR);
    char *code = read_all(argv[1], NULL);
    if (!code) { fprintf(stderr, "check_app: cannot read %s\n", argv[1]); return 2; }
    badge_script_host_t h = {.now_ms = now_ms, .log = log_line, .lib = lib, .text = text, .has = has,
                             .present = present, .trial = trial, .mem_limit = BADGE_SCRIPT_CHECK_MEMORY,
                             .step_limit = BADGE_SCRIPT_STEP_LIMIT, .frame_step_limit = BADGE_SCRIPT_FRAME_STEPS};
    badge_script_t *s = badge_script_new(&h);
    const char *e = s ? badge_script_load(s, "new@check", code) : "no memory";
    if (e && !strncmp(e, "load: ", 6)) e += 6;
    printf("%s\n", e ? e : "ok");
    badge_script_free(s);
    free(code);
    return e ? 1 : 0;
}
