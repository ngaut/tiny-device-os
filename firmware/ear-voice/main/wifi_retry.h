/* Brief radio failures deserve quick retries. Missing networks and
   rejected credentials should not keep the radio busy. */
#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

/* Preserve an existing association or join only when identity and credentials
   are unchanged. Failed/offline connections must still be retried. */
static inline bool wifi_reuse_connection(bool busy,const char *active,const char *saved_pass,
                                        const char *requested,const char *requested_pass)
{
    return busy && !strcmp(active,requested) && !strcmp(saved_pass,requested_pass);
}

/* Automatic joins require a visible, compatible saved network. Hidden
   networks can still be joined by an explicit user request. */
static inline bool wifi_saved_visible(const char *saved, bool secured,
                                      const char *seen, bool open)
{
    return *saved && *seen && !strcmp(saved,seen) && secured!=open;
}

static inline uint32_t wifi_search_ms(uint32_t previous)
{
    return previous<15000 ? 15000 : previous>=30000 ? 60000 : previous*2;
}

static inline uint32_t wifi_retry_ms(uint32_t previous, bool slow)
{
    uint32_t floor = slow ? 3000 : 250;
    uint32_t delay = previous >= 15000 ? 30000 : previous * 2;
    return delay < floor ? floor : delay;
}

/* Wake for queued commands or the retry deadline, whichever comes first. */
static inline uint32_t wifi_idle_wait_ms(int64_t now, int64_t due)
{
    if (now >= due) return 0;
    return due - now > 500 ? 500 : (uint32_t)(due - now);
}
