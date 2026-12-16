/* wake_turn.h: a hands-free turn records until its pause; right after it, words while Jarvis decides go on
   from it; after a reply that waits, words start a follow-up; a cut turn, or one that ran out of time, has
   nothing going on after it. */
#include <assert.h>
#include <stdio.h>
#include "../../main/wake_turn.h"

/* 's' speech, '.' quiet: frames of 30 ms while recording; true when the turn ended */
static int ends_at(wake_turn_t *t, const char *pattern)
{
    for (int i = 0; pattern[i]; i++)
        if (wake_turn_record(t, pattern[i] == 's', 30)) return i;
    return -1;
}

/* frames while nothing records: 's' speech, '.' quiet, with allowed / deciding as given */
static int starts(wake_turn_t *t, const char *pattern, bool allowed, bool deciding, int *which)
{
    for (int i = 0; pattern[i]; i++) {
        int w = wake_turn_listen(t, allowed, deciding, pattern[i] == 's', 30);
        if (w) { *which = w; return i; }
    }
    *which = WAKE_NO_START;
    return -1;
}

static void quiet(char *out, int n) { for (int i = 0; i < n; i++) out[i] = '.'; out[n] = 0; }

int main(void)
{
    wake_turn_t t = {0};
    int which;
    char gap[600];

    /* a named turn ends on its pause, and the wearer may go on while Jarvis decides */
    wake_turn_start(&t, false);
    quiet(gap, 27);
    assert(ends_at(&t, "......................ssssssssssssss") == -1);    /* (past the wake phrase's tail) */
    assert(ends_at(&t, gap) == 26 && !t.recording);                       /* 800 ms of quiet: the pause */
    assert(wake_turn_listening(&t));
    assert(starts(&t, "...ssssssss", false, true, &which) == 10 && which == WAKE_GOES_ON);
    wake_turn_start(&t, true);
    assert(wake_turn_may(&t, false, true));                               /* until Jarvis answers its start */
    assert(!wake_turn_may(&t, false, false));                             /* Jarvis answered: it stops */

    /* a turn stopped from outside has nothing going on after it */
    wake_turn_stop(&t);
    assert(!wake_turn_listening(&t));

    /* a turn that ran out of time ends with nothing going on */
    wake_turn_start(&t, false);
    static char talk[700];
    for (int i = 0; i < 520; i++) talk[i] = 's';
    talk[520] = 0;
    assert(ends_at(&t, talk) >= 0 && !wake_turn_listening(&t));

    /* after a reply that waits for an answer: a follow-up, and no going on */
    wake_turn_start(&t, false);
    assert(ends_at(&t, "......................sssssssss...........................") >= 0);
    wake_turn_follow_up(&t);
    assert(!t.go_on.f.armed && wake_turn_listening(&t));
    assert(starts(&t, "ssssssss", false, true, &which) == -1);          /* not while Jarvis decides */
    assert(starts(&t, "....ssssssss", true, false, &which) == 11 && which == WAKE_FOLLOW_UP);
    assert(wake_turn_follow_open(&t) == false);

    /* going on needs Jarvis still deciding; a follow-up window ends on request */
    wake_turn_start(&t, false);
    assert(ends_at(&t, "......................sssssssss...........................") >= 0);
    assert(starts(&t, "ssssssssss", true, false, &which) == -1);         /* answered already: not going on */
    wake_turn_follow_up(&t);
    wake_turn_follow_end(&t);
    assert(!wake_turn_listening(&t));
    puts("wake turn: checks passed");
    return 0;
}
