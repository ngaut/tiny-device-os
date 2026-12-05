#include <assert.h>
#include <stdio.h>
#include "../../main/wifi_retry.h"

int main(void)
{
    assert(wifi_reuse_connection(true,"airport","","airport",""));
    assert(!wifi_reuse_connection(false,"airport","","airport",""));
    assert(!wifi_reuse_connection(true,"home","","airport",""));
    assert(!wifi_reuse_connection(true,"home","old","home","changed"));
    assert(!wifi_saved_visible("home",true,"cafe",false));
    assert(!wifi_saved_visible("home",true,"",false));
    assert(!wifi_saved_visible("home",true,"home",true));
    assert(!wifi_saved_visible("home",false,"home",false));
    assert(wifi_saved_visible("home",true,"home",false));
    assert(wifi_saved_visible("cafe",false,"cafe",true));
    assert(wifi_search_ms(0)==15000);
    assert(wifi_search_ms(15000)==30000);
    assert(wifi_search_ms(30000)==60000 && wifi_search_ms(60000)==60000);
    uint32_t delay = 0, total = 0;
    for (int i = 0; i < 3; ++i) {
        delay = wifi_retry_ms(delay, false);
        total += delay;
    }
    assert(total == 1750);
    assert(wifi_retry_ms(0, true) == 3000);
    assert(wifi_retry_ms(250, true) == 3000);
    for (int i = 0; i < 32; ++i) delay = wifi_retry_ms(delay, false);
    assert(delay == 30000 && wifi_retry_ms(delay, true) == delay);
    assert(wifi_idle_wait_ms(1000, 0) == 0);
    assert(wifi_idle_wait_ms(1000, 1250) == 250);
    assert(wifi_idle_wait_ms(1000, 9000) == 500);
    puts("Wi-Fi retry timing passed");
}
