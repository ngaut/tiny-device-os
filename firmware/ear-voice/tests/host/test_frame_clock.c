#include "../../main/frame_clock.h"
#include <assert.h>

int main(void)
{
    frame_clock_t shell = {0}, app = {0};
    unsigned shell_frames = 0, app_frames = 0;
    for (uint32_t t = 0; t < 1000000; t += 10000) {
        if (!frame_wait(&shell, t, 5, 0, true)) shell_frames++;
        if (!frame_wait(&app, t, 60, 0, true)) app_frames++;
    }
    assert(shell_frames == 5 && app_frames == 60);
    assert(frame_wait(&shell, 1000000, 0, 0, true) == UINT32_MAX);
    assert(!frame_wait(&app, 1000000, 15, 0, true));
    assert(frame_wait(&app, 1000001, 15, 0, false) == 66665);
    assert(!frame_wait(&app, 1010000, 60, 0, true));
    assert(!frame_wait(&app, 4000000, 60, 0, true));
    assert(frame_wait(&app, 4000000, 60, 0, true) == 16666);
    assert(!frame_wait(&shell, UINT32_MAX - 9999, 50, 0, true));
    assert(frame_wait(&shell, 9999, 50, 0, true) == 1);
    assert(!frame_wait(&shell, 10000, 50, 0, true));

    frame_clock_t heavy = {0};
    uint32_t budget = frame_budget(0, 30000);
    assert(budget == 40000);
    assert(!frame_wait(&heavy, 0, 60, budget, true));
    assert(frame_wait(&heavy, 30000, 60, budget+1, false) == 10000);
    assert(!frame_wait(&heavy, 40000, 60, budget, true));
    assert(!frame_wait(&heavy, 41000, 15, budget, true));
    assert(frame_wait(&heavy, 41000, 15, budget, false) == 66666);
    for (int i = 0; i < 40; i++) budget = frame_budget(budget, 2000);
    assert(budget < 3000);
    assert(!frame_wait(&heavy, 50000, 60, budget, true));
    assert(frame_wait(&heavy, 50000, 60, budget, false) == 16666);
}
