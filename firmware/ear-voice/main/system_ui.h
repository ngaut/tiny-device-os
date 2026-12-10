/* JUI1 is one trusted shell release. A disconnected sender cannot mix versions. */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "kernel_abi.h"

#define UI_BYTES KABI_LIMIT_UI_BYTES           /* abi/kernel.toml [limits] */
#define UI_RECOVER "JUI1-recover"
#define UI_COUNT KABI_SYSTEM_UI_COUNT       /* abi/kernel.toml [names] system_ui */

typedef struct {
    char *data;
    const char *code[UI_COUNT];
} system_ui_t;

/* On success swap exchanges the candidate and current releases. On
   failure each remains owned by its original caller. */
typedef uint8_t (*ui_swap_fn)(system_ui_t *candidate, bool force);
int ui_index(const char *name);
const char *ui_name(int index);
void ui_restore(system_ui_t *ui);
uint8_t ui_install(const char *digest, const char *data, size_t len, ui_swap_fn swap);
