"""Real C client: slow durable writes must not block network/audio or cross sessions.
Build firmware/ear-voice/tests/host/build.sh first. Uses loopback only.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'server')]
from aiohttp import WSMsgType, web
from jarvis import auth, pairing
from jarvis.lua_source import compact
from scripts.update_badge_ui import LIB, NAMES, package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


class StorageTransport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = self.root / 'files'
        self.files.mkdir()
        (self.files / '.system-ui').write_bytes(package())
        self.connected = asyncio.Queue()
        self.received = []
        self.lines = []
        self.sockets = []
        self.started = asyncio.Event()
        self.pong = asyncio.Event()
        self.speaking = asyncio.Event()
        self.proc = None
        store = auth.DeviceStore(self.root / 'devices', '')
        device, key = store.add("fixture", "127.0.0.1")
        (self.root / 'key').write_text(f"{device}:{key}")
        async def badge(request):
            ws = web.WebSocketResponse(autoping=False)
            await ws.prepare(request)
            self.sockets.append(ws)
            hello = await ws.receive_json()
            proof = await auth.handshake(ws, hello, store)
            if not proof:
                return ws
            await ws.send_json({'type': 'welcome', 'session': len(self.sockets)})
            await self.connected.put((ws, hello, proof))
            async for message in ws:
                if message.type == WSMsgType.TEXT:
                    self.received.append((ws, json.loads(message.data), time.monotonic()))
                elif message.type == WSMsgType.PONG:
                    self.pong.set()
                elif message.type == WSMsgType.PING:
                    await ws.pong(message.data)
            return ws
        app = web.Application()
        app.router.add_get('/badge', badge)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.discovery = await pairing.start_discovery('127.0.0.1', 0, port)
        self.port = self.discovery.get_extra_info('sockname')[1]

    async def asyncTearDown(self):
        if self.proc:
            if self.proc.returncode is None:
                self.proc.terminate()
            await self.proc.wait()
            await asyncio.gather(*self.readers)
        for ws in self.sockets:
            await ws.close()
        self.discovery.close()
        await self.runner.cleanup()
        self.assertFalse(any('ERROR: AddressSanitizer' in line or 'runtime error:' in line for line in self.lines), self.lines)

    async def start(self, fail=False, seconds=10, stable_ms=None):
        env = dict(os.environ, JV_FILES_DIR=str(self.files), JV_KEY_FILE=str(self.root / 'key'),
                   JV_FILE_DELAY_MS='1400', ASAN_OPTIONS='detect_leaks=0')
        if stable_ms:
            env['JV_STABLE_MS'] = str(stable_ms)          # a healthy connection this soon (the badge: 30 s)
        if fail:
            env['JV_FILE_FAIL'] = '1'
        self.proc = await asyncio.create_subprocess_exec(str(SIM), '127.0.0.1', str(self.port), '-', str(seconds),
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
        async def read(stream):
            while raw := await stream.readline():
                line = raw.decode(errors='replace').strip()
                self.lines.append(line)
                if 'STORAGE_SLOW_BEGIN' in line:
                    self.started.set()
                if line == 'PHASE speaking':
                    self.speaking.set()
        self.readers = [asyncio.create_task(read(self.proc.stdout)), asyncio.create_task(read(self.proc.stderr))]
        try:
            return await asyncio.wait_for(self.connected.get(), 4)
        except TimeoutError:
            self.fail('No connection: ' + '\n'.join(self.lines))

    async def send(self, connection, name, source):
        ws, _, (_, cnonce, snonce, key) = connection
        await ws.send_json({'type': 'file', 'name': name, 'data': source,
                           'sig': auth.file_sig(key, snonce, cnonce, name, source.encode())})

    async def ack(self, ws, name, after=0, timeout=3):
        async def wait():
            while True:
                for socket, msg, at in self.received:
                    if socket is ws and at >= after and msg.get('type') == 'file_status' and msg.get('name') == name:
                        return msg, at
                await asyncio.sleep(.01)
        return await asyncio.wait_for(wait(), timeout)

    async def test_slow_write_keeps_audio_network_and_the_ui_alive(self):
        connection = await self.start()
        ws, hello, _ = connection
        self.assertLessEqual(set(NAMES), set(hello['files']))           # the UI release's libraries
        expected = hashlib.sha256(compact((LIB / 'display.lua').read_bytes())).hexdigest()
        self.assertEqual(hello['files']['display'], expected)
        started = time.monotonic()
        await self.send(connection, 'slow_probe', 'return {value=1}')
        await asyncio.wait_for(self.started.wait(), 1)
        await ws.ping(b'while saving')
        await ws.send_json({'type': 'status', 'phase': 'speaking'})
        await ws.send_bytes(b'\x02' + b'\x01\x00' * 320)
        await asyncio.wait_for(asyncio.gather(self.pong.wait(), self.speaking.wait()), .6)
        self.assertFalse(any(m.get('name') == 'slow_probe' for _, m, _ in self.received))
        await self.send(connection, 'display', "error('must not replace the UI')")
        refused, _ = await self.ack(ws, 'display', timeout=.6)        # the UI installs over USB only
        self.assertFalse(refused['ok'])
        self.assertIn('system UI', refused['error'])
        self.assertFalse((self.files / 'display').exists())
        await self.send(connection, 'other_probe', 'return {}')
        busy, _ = await self.ack(ws, 'other_probe', timeout=.6)
        self.assertFalse(busy['ok'])
        self.assertIn('storage busy', busy['error'])
        saved, when = await self.ack(ws, 'slow_probe')
        self.assertTrue(saved['ok'])
        self.assertGreater(when-started, 1.3)
        self.assertEqual((self.files / 'slow_probe').read_text(), 'return {value=1}')
        again = time.monotonic()
        await self.send(connection, 'slow_probe', 'return {value=1}')
        same, _ = await self.ack(ws, 'slow_probe', after=again, timeout=.6)
        self.assertTrue(same['ok'])
        self.assertEqual(sum('STORAGE_SLOW_BEGIN' in line for line in self.lines), 1)
        self.assertEqual(sum('script shell running' in line for line in self.lines), 1)
        await ws.send_json({'type': 'status', 'phase': 'idle'})
        # Consume output after graceful simulator completion to verify audio was delivered.
        await asyncio.wait_for(self.proc.wait(), 12)
        await asyncio.gather(*self.readers)
        self.assertIn('AUDIO 320', self.lines)

    async def test_stable_session_resets_flapping_reconnect_delay(self):
        conn = await self.start(seconds=30, stable_ms=5000)
        for minimum, maximum, healthy in ((1, 3, False), (2, 4, False),
                                          (0, 1.2, True), (1, 3, False)):
            if healthy:
                await asyncio.sleep(5.2)
            # Let the client consume welcome before closing from the server side.
            await asyncio.sleep(.1)
            started = time.monotonic()
            await conn[0].close()
            conn = await asyncio.wait_for(self.connected.get(), maximum)
            self.assertGreaterEqual(time.monotonic() - started, minimum)

    async def test_failed_write_preserves_old_file(self):
        (self.files / 'slow_probe').write_text('return {old=true}')
        connection = await self.start(fail=True)
        await self.send(connection, 'slow_probe', 'return {new=true}')
        result, _ = await self.ack(connection[0], 'slow_probe')
        self.assertFalse(result['ok'])
        self.assertEqual((self.files / 'slow_probe').read_text(), 'return {old=true}')

    async def test_reconnect_discards_old_reply_and_authenticates_new_request(self):
        connection = await self.start()
        await self.send(connection, 'slow_probe', 'return {old=true}')
        await asyncio.wait_for(self.started.wait(), 1)
        await connection[0].close()
        new = await asyncio.wait_for(self.connected.get(), 4)
        await asyncio.sleep(1.6)
        self.assertFalse(any(ws is new[0] and m.get('name') == 'slow_probe' for ws, m, _ in self.received))
        await self.send(new, 'fresh_probe', 'return {new=true}')
        result, _ = await self.ack(new[0], 'fresh_probe')
        self.assertTrue(result['ok'])
        self.assertEqual((self.files / 'fresh_probe').read_text(), 'return {new=true}')


if __name__ == '__main__':
    unittest.main()
