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
    def test_shell_decides_one_and_two_presses(self):
        """The real shell (shell.lua) in the simulator: a press that wakes the screen does nothing more,
        the next sleeps it, two go Home, a hold (talking: offline here) asks for nothing."""
        import hashlib, sys
        sys.path.insert(0, str(ROOT))
        from scripts.update_badge_ui import package
        from scripts.checkout_tmp import SIM
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / 'files'
            files.mkdir()
            (files / '.system-ui').write_bytes(package())
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'), JV_IP_DELAY_MS='9000',
                       ASAN_OPTIONS='detect_leaks=0', JV_STANDBY_AT='400',
                       JV_KEYS='1000:80,2000:80,3000:80,3150:80,4000:600')
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '5'], env=env, capture_output=True,
                                 text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            actions = [l.split()[1] for l in run.stdout.splitlines() if l.startswith('ACTION ')]
            self.assertEqual(actions, ['sleep', 'home'], run.stdout[-2000:])     # (the hold: no action)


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
    /* Switch bounce cannot create an extra press. */
    light=0; advance(true,5); advance(false,5);
    advance(true,8); advance(false,500);
    assert(downs==0 && sleeps==0);
    /* With a shell, every press goes to it (shell.lua decides what one and two presses and a hold
       mean): the kernel neither sleeps, goes Home nor talks. */
    click(); advance(false,600);
    click(); advance(false,600);
    click(); click(); advance(false,600);
    advance(true,350); advance(false,600);
    assert(downs==5 && ups==5 && sleeps==0 && homes==0 && talks==0 && offs==0);
    /* Three presses turn the badge off, shell or not. */
    click(); click(); click(); assert(offs==1 && sleeps==0);
    advance(false,600);
    /* The debug key: its presses reach the shell as the key's do; a real press cancels it. */
    s_vkey_ms[0]=80, s_vkey_ms[1]=120, s_vkey_ms[2]=80, s_vkey_n=3;
    atomic_store(&s_vkey_result,0); atomic_store(&s_vkey_ready,true);
    advance(false,800);
    assert(downs==10 && homes==0 && atomic_load(&s_vkey_result)==1 && !s_vkey_active);
    s_vkey_ms[0]=800, s_vkey_n=1;
    atomic_store(&s_vkey_result,0); atomic_store(&s_vkey_ready,true);
    advance(false,100); advance(true,100);
    assert(atomic_load(&s_vkey_result)==2 && !s_vkey_active);
    advance(false,600);
    (void)s_vkey_busy;                             /* (the USB side's guard: not used here) */
    /* Without a shell (safe mode): once sleeps unless that press woke the screen, twice goes Home,
       a hold talks, three turn it off. */
    shell=false; light=20; homes=sleeps=0;
    click(); advance(false,600); assert(sleeps==1 && light==0);
    click(); advance(false,600); assert(sleeps==1);
    light=20; click(); click(); advance(false,600); assert(homes==1 && sleeps==1);
    advance(true,350); advance(false,600); assert(talks==1 && sleeps==1);
    click(); click(); click(); assert(offs==2);
    puts("Native button: boot guard, bounce, presses to the shell, triple off, debug key, safe mode passed");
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
