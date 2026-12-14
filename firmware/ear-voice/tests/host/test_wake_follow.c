/* wake_follow.h: speech right after an answer starts a turn; silence, a cough, or later speech do not. */
#include <assert.h>
#include <stdio.h>
#include "../../main/wake_follow.h"

static int frames_until_start(wake_follow_t *f, const char *pattern)   /* 's' speech, '.' quiet, 'p' playing */
{
    for (int i = 0; pattern[i]; i++)
        if (wake_follow_step(f, pattern[i] != 'p', pattern[i] == 's', 30)) return i;
    return -1;
}

int main(void)
{
    wake_follow_t f = {0};
    assert(frames_until_start(&f, "ssssssssssss") == -1);                       /* not armed: nothing */
    wake_follow_arm(&f);
    assert(frames_until_start(&f, "pppppppp....ssssssssss") == 19);             /* after the answer plays */
    assert(!f.armed);
    wake_follow_arm(&f);
    assert(frames_until_start(&f, "ss.....s.....") == -1);                      /* a cough: nothing */
    wake_follow_arm(&f);
    assert(frames_until_start(&f, "s.s.s.s.s.s.s.s.s.s.s.s.s.s.s.s.") == -1);   /* noise flickering: nothing */
    char quiet[200]; for (int i = 0; i < 199; i++) quiet[i] = '.'; quiet[199] = 0;
    wake_follow_arm(&f);
    assert(frames_until_start(&f, quiet) == -1 && !f.armed);                    /* 6 s of quiet: closed */
    assert(frames_until_start(&f, "ssssssssss") == -1);                         /* speech later: nothing */
    wake_follow_arm(&f);
    assert(frames_until_start(&f, "...p.ssssssssss") == -1 && !f.armed);        /* a sound in the window ends it */
    wake_follow_arm(&f);
    assert(frames_until_start(&f, "ssss.sssss") == 9);                          /* one dropped frame is forgiven */
    puts("wake follow: 7 checks passed");
    return 0;
}
