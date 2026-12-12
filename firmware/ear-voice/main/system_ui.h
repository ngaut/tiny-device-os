/* JUI1 is one trusted system UI release, installed over USB: the Lua libraries it names, each with its
   code. The release says which libraries are the system's; the firmware has no list of its own beyond
   its offline copy (the recovery UI). A disconnected sender cannot mix versions. */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "kernel_abi.h"

#define UI_BYTES KABI_LIMIT_UI_BYTES           /* abi/kernel.toml [limits] */
#define UI_FILES KABI_LIMIT_UI_FILES
#define UI_RECOVER "JUI1-recover"

typedef struct {
    char *data;                     /* the release (names and code point into it), or NULL: none */
    int count;
    const char *name[UI_FILES];
    const char *code[UI_FILES];
} system_ui_t;

/* On success swap exchanges the candidate and current releases. On
   failure each remains owned by its original caller. */
typedef uint8_t (*ui_swap_fn)(system_ui_t *candidate, bool force);
int ui_find(const system_ui_t *ui, const char *name);       /* its index, or -1 */
void ui_restore(system_ui_t *ui);
uint8_t ui_install(const char *digest, const char *data, size_t len, ui_swap_fn swap);
