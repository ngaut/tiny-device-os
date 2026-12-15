"""Inspect and operate a badge over USB, without Wi-Fi or replacing its Lua UI.

Coordinates are full-screen pixels (0..359). Gestures enter the normal kernel
input path. A successful gesture reply means released, not that a control acted;
verify the following screen/status. No command is retried automatically.
The same commands, with JSON output, are subcommands of scripts/badge.py.
"""
import argparse
import json
import secrets
from pathlib import Path
import sys
import time

if __package__:
    from .touch_report import record as record_touches
    from .finger import finger_path, validate as validate_trace
    from .badge_screen import SCREEN_BYTES, decode_screen, png  # noqa: F401 (re-exported)
else:
    from touch_report import record as record_touches
    from finger import finger_path, validate as validate_trace
    from badge_screen import SCREEN_BYTES, decode_screen, png  # noqa: F401 (re-exported)

# Re-exported from badge_usb, which needs pyserial: imported on first use, so that scripts/badge.py
# can list these commands (and show their --help) in any Python.
USB_NAMES = ('Client', 'DebugBusy', 'TURN_SECONDS', 'connection', 'relay_paused', 'target')


def usb():
    """The badge_usb module (pyserial)."""
    if __package__:
        from . import badge_usb
    else:
        import badge_usb
    return badge_usb


def __getattr__(name):
    if name in USB_NAMES:
        return getattr(usb(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


MOVES = ('shake', 'tilt_left', 'tilt_right', 'tip_forward', 'tip_back', 'face_down')


def add_commands(sub, parents=()):
    """Add every debug command to an argparse subparsers object; returns their names."""
    parents = list(parents)

    def command(name, **kw):
        return sub.add_parser(name, parents=parents, **kw)
    command('status', help='The badge\'s status: apps, link, screen, memory (JSON)')
    command('areas', help='Show the active shared Lua hit map in screen coordinates')
    p = command('record-touches', help='Save actual touch paths, tap-area overlays and sampled frames')
    p.add_argument('directory', type=Path)
    p.add_argument('--seconds', type=int, default=20)
    p = command('quiet-voice', help='Run one hands-free voice turn with both speakers silent')
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--say', metavar='TEXT', help='Synthesize the wake phrase and request to a file on macOS')
    group.add_argument('--wav', type=Path, help='16 kHz mono PCM16 WAV containing wake phrase and request')
    p = command('wake-check', help='How often the badge hears "Jarvis", in silence: no sound, no turn, no model')
    p.add_argument('--settings', nargs='+', help='Among: before, auto-gain, "auto-gain 0.58", "auto-gain 0.55", "gate vad", "gate room x1.5", "gate room x2", "gate room x3"')
    p.add_argument('--follow-up', action='store_true', help='Check follow-ups instead: words right after an answer, no name')
    command('motion', help='Compare the live sensor and the last reading delivered to Lua')
    p = command('tilt', help='Temporarily feed an absolute pose to the running motion app')
    p.add_argument('pitch', type=int)
    p.add_argument('roll', type=int)
    p.add_argument('--ms', type=int, default=1000, help='0 to cancel, maximum 5000')
    p = command('move', help='Feed a made-up gesture motion (1.6 s) to the shell\'s detector and the app')
    p.add_argument('name', choices=MOVES)
    p = command('mic', help='Feed a made-up microphone level to the app (a clap: 85 for 150 ms)')
    p.add_argument('level', type=int, help='0..100')
    p.add_argument('--ms', type=int, default=150, help='how long, maximum 5000')
    p = command('network', help='Check Internet access/captive portal from the badge')
    p.add_argument('--url', help='Explicit URL to inspect; redirects are never followed automatically')
    p.add_argument('--data-stdin', action='store_true', help='Explicitly submit a form body from stdin')
    p = command('screen', help='Save the screen as a PNG')
    p.add_argument('output', type=Path)
    p = command('source', help="Save the Lua source of the app on screen")
    p.add_argument('output', type=Path)
    for name, what in (('tap', 'Tap'), ('hold', 'Press and hold'), ('swipe', 'Swipe from x y to end_x end_y')):
        p = command(name, help=f'{what} with an injected finger; verify the result on screen')
        p.add_argument('x', type=int)
        p.add_argument('y', type=int)
        if name == 'swipe':
            p.add_argument('end_x', type=int)
            p.add_argument('end_y', type=int)
        p.add_argument('--ms', type=int, default={'tap': 120, 'hold': 800, 'swipe': 500}[name])
        p.add_argument('--screen', type=Path, help='Save the following screen')
    p = command('key', help='Press the key as a finger would: click (screen off), double (Home), hold (talk)')
    p.add_argument('press', choices=['click', 'double', 'hold'])
    p.add_argument('--ms', type=int, help='hold: how long (default 800)')
    p.add_argument('--screen', type=Path, help='Save the following screen')
    p = command('finger', help='Replay one imperfect contact and print its timed path')
    p.add_argument('x', type=int)
    p.add_argument('y', type=int)
    p.add_argument('--profile', choices=['tap', 'careful', 'swipe'], default='tap')
    p.add_argument('--end', type=int, nargs=2, metavar=('X', 'Y'))
    p.add_argument('--seed', type=int, help='Repeat the same aim error, roll and duration')
    p.add_argument('--screen', type=Path)
    p = command('trace', help='Replay a JSON array of [ms,x,y] samples')
    p.add_argument('path', type=Path)
    p.add_argument('--screen', type=Path)
    p = command('logs', help='Print the badge log for a while (at most 60 s)')
    p.add_argument('--seconds', type=float, default=10)
    p = command('capture', help='Save status, screen and a short log into a new directory')
    p.add_argument('directory', type=Path)
    p = command('wifi', help='Scan for Wi-Fi networks, or join one')
    w = p.add_subparsers(dest='wifi_command', required=True)
    w.add_parser('scan')
    p = w.add_parser('join')
    p.add_argument('ssid')
    p.add_argument('--password-stdin', action='store_true')
    p = command('jarvis-host', help='Point the badge at a Cloud Jarvis host, or "" for the local one '
                '(this Mac over usb_bridge.py, or its network); used from its next connection')
    p.add_argument('host')
    return list(sub.choices)


def check(args, error):
    """Refuse bad arguments before connecting (error: argparse's parser.error)."""
    if args.command == 'logs' and not 0 < args.seconds <= 60:
        error('--seconds must be 0..60')


def _reply(data):
    """A badge reply as data: its JSON, else its text."""
    text = data.decode()
    try:
        return json.loads(text)
    except ValueError:
        return {'reply': text}


def run(args, client, say=print, note=print):
    """Run one parsed command on a connected Client and return its result as data (scripts/badge.py
    prints it as JSON). say() gets the result lines this tool has always printed; note() progress
    worth keeping if the command then fails (a finger's seed)."""
    def screen_after():
        if not getattr(args, 'screen', None):
            return None
        client.screen(args.screen)
        say(args.screen.resolve())
        return str(args.screen.resolve())

    if args.command == 'status':
        result = client.status()
        say(json.dumps(result, indent=2))
        return result
    if args.command == 'quiet-voice':
        if __package__:
            from . import quiet_voice
        else:
            import quiet_voice
        pcm = quiet_voice.fixture(args.say, args.wav)
        result = quiet_voice.finish(client, quiet_voice.start(client, pcm))
        say(json.dumps(result, indent=2, ensure_ascii=False))
        return result
    if args.command == 'wake-check':
        if __package__:
            from . import wake_check
        else:
            import wake_check
        result = (wake_check.follow_check(client, say) if args.follow_up
                  else wake_check.run(client, args.settings, say))
        say(json.dumps(result, indent=2, ensure_ascii=False))
        return result
    if args.command == 'mic':
        client.request('mic.level', level=args.level, ms=args.ms)
        say(json.dumps({'injected_mic_level': args.level, 'ms': args.ms}))
        return {'level': args.level}
    if args.command in ('motion', 'tilt', 'move'):
        if args.command == 'tilt':
            client.request('motion.tilt', pitch=args.pitch, roll=args.roll, ms=args.ms)
            time.sleep(.1)
        elif args.command == 'move':
            client.request('motion.move', name=args.name)
            time.sleep(1.7)                  # the whole move, so the status shows what it left
        motion = client.status().get('motion')
        if motion is None:
            raise RuntimeError('Motion diagnostics require updated badge firmware')
        say(json.dumps(motion, indent=2))
        return motion
    if args.command == 'network':
        fields = {}
        if args.url:
            fields['url'] = args.url
        if args.data_stdin:
            fields['body'] = sys.stdin.read()
        _, data = client.request('network.probe', **fields)
        result = json.loads(data)
        say(json.dumps(result, indent=2))
        return result
    if args.command == 'source':
        _, data = client.request('source')
        app = json.loads(data)
        args.output.write_text(app['source'])
        say(f"slot {app['slot']}: {args.output.resolve()}")
        return {'slot': app['slot'], 'source': str(args.output.resolve())}
    if args.command == 'screen':
        client.screen(args.output)
        say(args.output.resolve())
        return {'screen': str(args.output.resolve())}
    if args.command in ('tap', 'hold', 'swipe'):
        client.gesture(args.x, args.y, getattr(args, 'end_x', args.x), getattr(args, 'end_y', args.y), args.ms)
        say('Gesture released. Verify the resulting screen or status.')
        return {'released': True, 'screen': screen_after()}
    if args.command == 'key':
        ms = [args.ms] if args.press == 'hold' and args.ms else client.KEY_PRESSES[args.press]
        client.key(ms)
        say('Key released. Verify the resulting screen or status.')
        return {'released': True, 'ms': ms, 'screen': screen_after()}
    if args.command in ('finger', 'trace'):
        seed = None
        if args.command == 'finger':
            seed = args.seed if args.seed is not None else secrets.randbits(32)
            note(f'Seed {seed}')
            points = finger_path(args.x, args.y, seed=seed, profile=args.profile, end=args.end)
        else:
            points = validate_trace(json.loads(args.path.read_text()))
        say(json.dumps(points))
        client.trace(points)
        return {'seed': seed, 'points': points, 'released': True, 'screen': screen_after()}
    if args.command == 'record-touches':
        count = record_touches(client, args.directory, args.seconds)
        say(f'{count} completed contacts in {args.directory.resolve()}')
        return {'contacts': count, 'directory': str(args.directory.resolve())}
    if args.command == 'areas':
        result = client.hit_map()
        say(json.dumps(result, indent=2))
        return result
    if args.command == 'logs':
        text = client.listen(args.seconds)
        say(text)
        return text
    if args.command == 'capture':
        args.directory.mkdir(parents=True, exist_ok=False)
        (args.directory/'status.json').write_text(json.dumps(client.status(), indent=2)+'\n')
        client.screen(args.directory/'screen.png')
        (args.directory/'usb.log').write_text(client.listen(2))
        say(args.directory.resolve())
        return {'capture': str(args.directory.resolve())}
    if args.command == 'wifi':
        fields = {}
        if args.wifi_command == 'join':
            fields['ssid'] = args.ssid
            if args.password_stdin:
                fields['password'] = sys.stdin.readline().rstrip('\r\n')
        _, data = client.request('wifi.'+args.wifi_command, **fields)
        say(data.decode())
        return _reply(data)
    if args.command == 'jarvis-host':
        _, data = client.request('jarvis.host', host=args.host)
        say(data.decode())
        return _reply(data)
    raise ValueError(f'Unknown command {args.command}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--badge', default='', help='Badge MAC or suffix, e.g. A1:B2 (default: the only badge on USB)')
    add_commands(parser.add_subparsers(dest='command', required=True))
    args = parser.parse_args()
    check(args, parser.error)
    badge_usb = usb()
    with badge_usb.connection(args.badge) as device:
        out = lambda line: print(line, flush=True)  # noqa: E731
        run(args, badge_usb.Client(device), say=out, note=out)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as error:
        raise SystemExit(str(error))
