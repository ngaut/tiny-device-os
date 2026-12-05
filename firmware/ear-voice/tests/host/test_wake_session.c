#include "../../main/wake_session.h"
#include <assert.h>
int main(void)
{
    wake_session_t s={0};
    for (int i=0;i<166;i++) assert(!wake_session_step(&s,false,30));
    assert(wake_session_step(&s,false,30)); /* no follow-up speech ends at five seconds */
    s=(wake_session_t){0};
    for (int i=0;i<20;i++) assert(!wake_session_step(&s,true,30));
    assert(s.speech==0); /* wake phrase tail is not a command */
    for (int i=0;i<8;i++) assert(!wake_session_step(&s,true,30));
    for (int i=0;i<20;i++) assert(!wake_session_step(&s,false,30));
    assert(!wake_session_step(&s,true,30)); /* an ordinary pause does not stop dictation */
    for (int i=0;i<26;i++) assert(!wake_session_step(&s,false,30));
    assert(wake_session_step(&s,false,30));
    /* A wake tail followed by a pause must not end the turn before the command. */
    s=(wake_session_t){0};
    for (int i=0;i<16;i++) assert(!wake_session_step(&s,true,30));
    for (int i=0;i<40;i++) assert(!wake_session_step(&s,false,30));
    assert(s.speech==0);
    for (int i=0;i<8;i++) assert(!wake_session_step(&s,true,30));
    for (int i=0;i<26;i++) assert(!wake_session_step(&s,false,30));
    assert(wake_session_step(&s,false,30));
    s=(wake_session_t){0};
    for (int i=0;i<499;i++) assert(!wake_session_step(&s,true,30));
    assert(wake_session_step(&s,true,30)); /* bounded even with continuous noise */
}
