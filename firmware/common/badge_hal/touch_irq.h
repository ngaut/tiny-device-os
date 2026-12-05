#pragma once
#include <stdatomic.h>
#include <stdbool.h>

/* A CST816 interrupt can end before the awakened task reads the pin. */
static inline void touch_irq_record(atomic_uint *pending)
{
    atomic_store_explicit(pending, 1, memory_order_relaxed);
}

static inline bool touch_irq_take(atomic_uint *pending, bool low)
{
    return atomic_exchange_explicit(pending, 0, memory_order_relaxed) || low;
}
