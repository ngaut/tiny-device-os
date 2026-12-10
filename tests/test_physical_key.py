"""Compile the production static button handler with a fake GPIO and clock.

This covers native debounce/click classification; test_ui_sleep separately runs
its emitted key events through the real Lua runtime and installed UI package.
No GPIO, interrupt delivery or physical switch is simulated by the Lua tests.
"""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PhysicalKey(unittest.TestCase):
    def test_native_wake_and_click_handling(self):
        source = (ROOT / 'firmware/ear-voice/main/kernel.c').read_text()
        # Compile the actual private handler, not a second implementation of it.
        constants = '\n'.join(re.findall(
            r'^#define (?:TALK_AFTER_MS|CLICK_GAP_US|DEBOUNCE_US) .+$', source, re.M))
        state = re.search(r'^static struct .* s_key;$', source, re.M).group()
        handler = source.split('static void key(int64_t now)\n', 1)[1].split(
            '\nstatic void actions(void)', 1)[0]
        # The debug key's state and its sampler, as compiled (USB debug "key": presses fed to key()).
        vkey = source.split('static atomic_bool s_vkey_ready', 1)[1].split('\nconst char *kernel_debug_key', 1)[0]
        vkey_down = source.split('static bool vkey_down(int64_t now)\n', 1)[1].split(
            '\nstatic touch_capture_t capture;', 1)[0]
        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdatomic.h>
#define KERNEL_DEBUG_KEY_MAX 7
static bool gpio, shell=true;
static unsigned light=20, downs, ups, sleeps, homes, offs, talks;
static int64_t clock_us;
static bool hal_key_down(void) { return gpio; }
static bool script_shell_running(void) { return shell; }
static unsigned hal_lcd_get_backlight(void) { return light; }
static void script_key(bool down, uint32_t held) {
    (void)held;
    if(down) downs++; else ups++;
    light=20; /* Native brightness restore is tested with real Lua separately. */
}
static void standby(void) { sleeps++; light=0; }
static void script_home(void) { homes++; }
static void hal_power_off(void) { offs++; }
static void safe_talk(bool on) { if(on) talks++; }
'''
        checks = r'''
static void advance(bool down, unsigned ms) {
    gpio=down;
    for(unsigned i=0;i<ms;i++) { clock_us+=1000; key(clock_us); }
}
static void click(void) { advance(true,80); advance(false,30); }
int main(void) {
    /* A held boot/wake-from-deep-sleep key must not turn off the new screen. */
    advance(true,1000); advance(false,500);
    assert(downs==0 && sleeps==0 && light==20);
    /* Switch bounce cannot create an extra click or wake. */
    light=0; advance(true,5); advance(false,5);
    advance(true,8); advance(false,500);
    assert(downs==0 && sleeps==0 && light==0);
    /* A real wake survives release AND the 400 ms click-classification delay. */
    click(); advance(false,600);
    assert(downs==1 && ups==1 && light==20 && sleeps==0);
    /* The next single click while awake still means standby. */
    click(); advance(false,600);
    assert(light==0 && sleeps==1);
    /* Repeated wake/sleep cycles must refresh the remembered wake flag. */
    for(unsigned i=0;i<3;i++) {
        click(); advance(false,600); assert(light==20 && sleeps==1+i);
        click(); advance(false,600); assert(light==0 && sleeps==2+i);
    }
    /* A slow Lua dispatch must not make native click handling re-sleep. */
    click(); light=0; advance(false,600);
    assert(sleeps==4); light=20;
    /* Double click remains Home, including when the first press wakes. */
    light=0; click(); click(); advance(false,600);
    assert(homes==1 && sleeps==4 && light==20 && offs==0);
    /* Holding to speak must not become a short single-click standby. */
    advance(true,350); advance(false,600);
    assert(sleeps==4 && offs==0 && light==20);
    /* Triple click retains power-off, without an intermediate standby. */
    click(); click(); click(); assert(offs==1 && sleeps==4);
    /* The debug key: a double click pattern goes Home by the same rules; a real press cancels it. */
    advance(false,600);
    s_vkey_ms[0]=80, s_vkey_ms[1]=120, s_vkey_ms[2]=80, s_vkey_n=3;
    atomic_store(&s_vkey_result,0); atomic_store(&s_vkey_ready,true);
    advance(false,800);
    assert(homes==2 && atomic_load(&s_vkey_result)==1 && !s_vkey_active);
    s_vkey_ms[0]=800, s_vkey_n=1;
    atomic_store(&s_vkey_result,0); atomic_store(&s_vkey_ready,true);
    advance(false,100); advance(true,100);
    assert(atomic_load(&s_vkey_result)==2 && !s_vkey_active);
    (void)s_vkey_busy;                             /* (the USB side's guard: not used here) */
    puts("Native button: boot guard, bounce, wake, standby, repeated cycles, delayed Lua, double, hold, triple, debug key passed");
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            c = Path(tmp) / 'key.c'
            exe = Path(tmp) / 'key'
            c.write_text(harness + constants + '\n' + state + '\nstatic atomic_bool s_vkey_ready' + vkey
                         + '\nstatic bool vkey_down(int64_t now)\n' + vkey_down
                         + '\nstatic void key(int64_t now)\n' + handler + checks)
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            '-fsanitize=address,undefined', str(c), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True,
                           env=dict(os.environ, ASAN_OPTIONS='detect_leaks=0'))


if __name__ == '__main__':
    unittest.main()
