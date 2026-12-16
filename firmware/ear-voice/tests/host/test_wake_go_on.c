/* wake_go_on.h: words that carry on right after a pause, while Jarvis decides, start a turn; a cough,
   words before Jarvis thinks, words once it answered, or words begun late (a colleague) do not. */
#include <assert.h>
#include <stdio.h>
#include "../../main/wake_go_on.h"

/* 's' speech, '.' quiet while Jarvis decides, 'w' quiet before it thinks, 'a' it answered (playing) */
static int frames_until_start(wake_go_on_t *g, const char *pattern)
{
    for (int i = 0; pattern[i]; i++)
        if (wake_go_on_step(g, pattern[i] == 's' || pattern[i] == '.', pattern[i] == 's', 30)) return i;
    return -1;
}

static void repeat(char *out, char c, int n) { for (int i = 0; i < n; i++) out[i] = c; out[n] = 0; }

int main(void)
{
    wake_go_on_t g = {0};
    assert(frames_until_start(&g, "ssssssssss") == -1);                       /* not armed: nothing */
    wake_go_on_arm(&g);
    assert(frames_until_start(&g, "ww.....ssssssssss") == 14);                /* carries on: a turn */
    assert(!g.f.armed);
    wake_go_on_arm(&g);
    assert(frames_until_start(&g, "..ss.....s....") == -1);                   /* a cough: nothing */
    wake_go_on_arm(&g);
    assert(frames_until_start(&g, "...aaa..ssssssssss") == -1 && !g.f.armed); /* Jarvis answered: over */
    char late[200];
    repeat(late, '.', 90);                                                    /* 2.7 s of quiet */
    wake_go_on_arm(&g);
    assert(frames_until_start(&g, late) == -1 && !g.f.armed);                 /* past the gap: over */
    assert(frames_until_start(&g, "ssssssssss") == -1);                       /* a colleague later: nothing */
    repeat(late, '.', 80);                                                    /* 2.4 s, then words */
    late[80] = 0;
    wake_go_on_arm(&g);
    assert(frames_until_start(&g, late) == -1 && g.f.armed);
    assert(frames_until_start(&g, "ssssssssss") == 7);                        /* begun in time: it finishes */
    puts("wake go on: 7 checks passed");
    return 0;
}
