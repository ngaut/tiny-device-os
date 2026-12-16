"""The real client against a small Jarvis: an unused link rests (Jarvis Cloud pays for every hour a
connection is open), what needs Jarvis wakes it without the wearer ever seeing it offline, a press
that wakes it keeps every word said while it reconnects, a resting link looks in on a timer, and an
unknown badge is refused before any WebSocket opens and then waits instead of retrying every minute."""
import asyncio
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'server')]
from aiohttp import web, WSMsgType  # noqa: E402
from jarvis import auth, pairing  # noqa: E402
from scripts.update_badge_ui import package  # noqa: E402
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)

SPEECH = 1000                         # the WAV's every sample: speech is easy to count on the wire


class Jarvis:
    """Just enough Jarvis: the real handshake, then it counts what arrives on each connection."""

    def __init__(self, store, refuse_unknown=False):
        self.store, self.refuse_unknown = store, refuse_unknown
        self.connections = []          # one dict per WebSocket: opened, closed, gestures, samples
        self.requests = []             # (path, query) of every request, refused or not
        self.turn_started = asyncio.Event()
        self.turn_ended = asyncio.Event()
        self.on_open = None            # (ws): what this Jarvis sends once the badge is welcome

    async def badge(self, request):
        self.requests.append((request.path, dict(request.query)))
        device = request.query.get('device')
        if self.refuse_unknown and device is not None and auth.unknown_before_upgrade(self.store, device):
            return web.Response(status=403, text='unknown device')
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        conn = {'opened': time.monotonic(), 'closed': None, 'gestures': [], 'speech': 0, 'turns': 0}
        self.connections.append(conn)
        try:
            hello = await ws.receive_json()
            if not await auth.handshake(ws, hello, self.store):
                return ws
            await ws.send_json({'type': 'welcome'})
            if self.on_open:
                await self.on_open(ws)
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    m = json.loads(message.data)
                    if m.get('type') == 'gesture':
                        conn['gestures'].append(m.get('name'))
                    elif m.get('type') == 'turn' and m.get('action') == 'start':
                        conn['turns'] += 1
                        self.turn_started.set()
                        await ws.send_json({'type': 'status', 'phase': 'listening'})
                    elif m.get('type') == 'turn' and m.get('action') == 'end':
                        self.turn_ended.set()
                        await ws.send_json({'type': 'status', 'phase': 'thinking'})
                        await ws.send_json({'type': 'status', 'phase': 'idle'})
                elif message.type == WSMsgType.BINARY and message.data[:1] == b'\x01':
                    conn['speech'] += sum(s[0] == SPEECH for s in struct.iter_unpack('<h', message.data[1:]))
        finally:
            conn['closed'] = time.monotonic()
        return ws


class LinkRest(unittest.IsolatedAsyncioTestCase):
    async def run_badge(self, seconds, env, register=True, refuse_unknown=False, until=None, speech_s=0,
                        on_open=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / 'files'
            files.mkdir()
            (files / '.system-ui').write_bytes(package())
            wav = '-'
            if speech_s:
                wav = str(root / 'speech.wav')
                with wave.open(wav, 'wb') as w:
                    w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
                    w.writeframes(struct.pack('<h', SPEECH) * int(16000 * speech_s))
            store = auth.DeviceStore(root / 'devices', '')
            device, key = store.add('fixture', '127.0.0.1')
            if not register:                                  # a badge this Jarvis has forgotten
                device = 'a1b2c3d4e5f6'
            (root / 'key').write_text(f'{device}:{key}')
            jarvis = Jarvis(store, refuse_unknown)
            jarvis.on_open = on_open
            app = web.Application()
            app.router.add_get('/badge', jarvis.badge)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            discovery = await pairing.start_discovery('127.0.0.1', 0, port)
            lines = []
            proc = await asyncio.create_subprocess_exec(
                str(SIM), '127.0.0.1', str(discovery.get_extra_info('sockname')[1]), wav, str(seconds),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env=dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                         ASAN_OPTIONS='detect_leaks=0', **env))

            async def read(stream):
                while raw := await stream.readline():
                    lines.append(raw.decode(errors='replace').rstrip())
            readers = [asyncio.create_task(read(proc.stdout)), asyncio.create_task(read(proc.stderr))]
            try:
                if until:
                    deadline = time.monotonic() + seconds
                    while not until(jarvis, lines) and time.monotonic() < deadline and proc.returncode is None:
                        await asyncio.sleep(0.1)
                    await asyncio.sleep(0.3)
                else:
                    await proc.wait()
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()
                await asyncio.gather(*readers)
                discovery.close()
                await runner.cleanup()
            self.assertFalse(any('ERROR: AddressSanitizer' in l or 'runtime error:' in l for l in lines),
                             '\n'.join(lines[-40:]))
            return jarvis, lines, device

    async def test_unused_link_rests_and_what_needs_jarvis_wakes_it_unseen(self):
        # rests 1.5 s after use; a shake at 4 s wakes it; it rests again; a press at 12 s after first
        # coming online wakes it and the whole second of speech arrives (the gaps leave room for a
        # loaded machine: the link must have rested again before the press)
        def done(j, lines):
            return j.turn_ended.is_set()
        jarvis, lines, _ = await self.run_badge(
            24, {'JV_IDLE_CLOSE_MS': '1500', 'JV_CHECKIN_MS': '600000', 'JV_SHAKE_AT': '4000',
                 'JV_TALK_AT': '12000'}, until=done, speech_s=1.0)
        conns = jarvis.connections
        log = '\n'.join(lines[-60:])
        self.assertGreaterEqual(len(conns), 3, log)
        first = conns[0]
        self.assertIsNotNone(first['closed'], log)
        self.assertLess(first['closed'] - first['opened'], 6, f'the unused link did not rest\n{log}')
        self.assertTrue(any('the link rests' in l for l in lines), log)
        shaken = [c for c in conns if 'shake' in c['gestures']]
        self.assertTrue(shaken and shaken[0] is not first, f'a shake did not wake the resting link\n{log}')
        talked = [c for c in conns if c['turns']]
        self.assertTrue(talked and talked[0] is not shaken[0], f'the press did not wake the link again\n{log}')
        self.assertGreaterEqual(talked[0]['speech'], 15500,
                                f'words said while the link woke were lost ({talked[0]["speech"]} of 16000)\n{log}')
        end = next((i for i, l in enumerate(lines) if l == 'PHASE idle'), len(lines))   # (then the test stops Jarvis)
        links = [l for l in lines[:end] if l.startswith('LINK ')]
        self.assertFalse([l for l in links if not l.startswith(('LINK FINDING', 'LINK CONNECTING', 'LINK ONLINE'))],
                         f'the wearer saw the resting link go offline: {links}')
        self.assertEqual(sum(l.startswith('LINK ONLINE') for l in links), 1,
                         f'waking a resting link must not announce a new connection: {links}')
        print(f"\n  {len(conns)} connections; rested after {first['closed'] - first['opened']:.1f} s; "
              f"speech kept {talked[0]['speech']} of 16000 samples", flush=True)

    async def test_a_large_message_reaches_the_shell_whole(self):
        # a table of words is 8 to 20 KB: the badge copies it in PSRAM (lua_runtime.c message_to)
        text = ''.join(f'Word number {i}\t第{i}个词\n' for i in range(900))
        async def send(ws):
            await asyncio.sleep(1.0)                               # (the shell is running)
            await ws.send_str(json.dumps({'type': 'shell_msg', 'data': {'probe': len(text), 'text': text}},
                                         ensure_ascii=False))
        jarvis, lines, _ = await self.run_badge(
            8, {'JV_IDLE_CLOSE_MS': '600000'}, on_open=send,
            until=lambda j, lines: any(l.startswith('SHELL message') for l in lines))
        got = [l for l in lines if l.startswith('SHELL message')]
        self.assertTrue(got, '\n'.join(lines[-30:]))
        data = json.loads(got[0][len('SHELL message '):])[0]
        self.assertEqual(data['text'], text, 'the message arrived cut or changed')
        self.assertGreater(len(text.encode('utf-8')), 20000)

    async def test_resting_link_looks_in_on_a_timer_and_rests_again(self):
        def done(j, lines):
            return len(j.connections) >= 3
        jarvis, lines, _ = await self.run_badge(
            12, {'JV_IDLE_CLOSE_MS': '1000', 'JV_CHECKIN_MS': '2500'}, until=done)
        conns = jarvis.connections
        log = '\n'.join(lines[-40:])
        self.assertGreaterEqual(len(conns), 3, log)
        for c in conns[1:-1]:
            self.assertIsNotNone(c['closed'], log)
            self.assertLess(c['closed'] - c['opened'], 3, f'a look-in stayed connected\n{log}')
        self.assertTrue(any('looking in' in l for l in lines), log)

    async def test_unknown_badge_is_refused_before_a_websocket_and_waits(self):
        def done(j, lines):
            return any('the next try in' in l for l in lines)
        jarvis, lines, device = await self.run_badge(8, {}, register=False, refuse_unknown=True, until=done)
        log = '\n'.join(lines[-40:])
        self.assertTrue(jarvis.requests, log)
        self.assertEqual(jarvis.requests[0][1].get('device'), device, f'the badge did not name its ID\n{log}')
        self.assertEqual(jarvis.connections, [], f'a WebSocket opened for an unknown badge\n{log}')
        self.assertTrue(any(l.startswith('LINK OFFLINE unregistered') for l in lines), log)
        self.assertTrue(any('the next try in 60 s' in l for l in lines), log)
        self.assertEqual(len(jarvis.requests), 1, f'it retried at once\n{log}')


if __name__ == '__main__':
    unittest.main()
