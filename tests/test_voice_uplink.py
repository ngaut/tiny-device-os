"""Real client, continuous microphone and slow uplink: stop must reach Cloud."""
import asyncio
import json
import os
import struct
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'server')]
from aiohttp import web, WSMsgType
from jarvis import auth,pairing
from scripts.update_badge_ui import package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


class VoiceUplink(unittest.IsolatedAsyncioTestCase):
    async def exercise(self,delay):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir()
            (files/'.system-ui').write_bytes(package())
            with wave.open(str(root/'speech.wav'),'wb') as wav:
                wav.setparams((1,2,16000,0,'NONE','not compressed'))
                wav.writeframes(b'\xe8\x03'*16000)
            store=auth.DeviceStore(root/'devices','')
            device, key = store.add("fixture", "127.0.0.1")
            (root/'key').write_text(f"{device}:{key}")
            pong=asyncio.Event();ended=asyncio.Event();started=asyncio.Event()
            lines=[];times={};counts={'samples':0,'after_end':0,'after_stop':0}
            async def badge(request):
                ws=web.WebSocketResponse(autoping=False);await ws.prepare(request)
                hello=await ws.receive_json()
                if not await auth.handshake(ws,hello,store):return ws
                await ws.send_json({'type':'welcome'})
                async for message in ws:
                    if message.type==WSMsgType.TEXT:
                        m=json.loads(message.data)
                        if m.get('type')=='turn' and m.get('action')=='start':
                            started.set();await ws.send_json({'type':'status','phase':'listening'})
                            await ws.ping(b'during microphone upload')
                        elif m.get('type')=='turn' and m.get('action')=='end':
                            times['end']=time.monotonic();ended.set()
                            await ws.send_json({'type':'status','phase':'thinking'})
                            await ws.send_json({'type':'status','phase':'speaking'})
                            await ws.send_bytes(b'\x02'+b'\x01\x00'*320)
                            await ws.send_json({'type':'status','phase':'idle'})
                    elif message.type==WSMsgType.BINARY and message.data[:1]==b'\x01':
                        counts['samples']+=(len(message.data)-1)//2
                        counts['after_stop']+=sum(s[0]==-1234 for s in struct.iter_unpack('<h',message.data[1:]))
                        if ended.is_set():counts['after_end']+=1
                    elif message.type==WSMsgType.PONG:pong.set()
                return ws
            app=web.Application();app.router.add_get('/badge',badge)
            runner=web.AppRunner(app);await runner.setup()
            site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
            port=site._server.sockets[0].getsockname()[1]
            discovery=await pairing.start_discovery('127.0.0.1',0,port)
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),
                     JV_UPLINK_DELAY_MS=str(delay),JV_MARK_AFTER_STOP='1',ASAN_OPTIONS='detect_leaks=0')
            proc=await asyncio.create_subprocess_exec(str(SIM),'127.0.0.1',str(discovery.get_extra_info('sockname')[1]),str(root/'speech.wav'),'8',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,env=env)
            async def read(stream):
                while raw:=await stream.readline():
                    line=raw.decode(errors='replace').strip();lines.append(line)
                    if line.startswith('HEARD '):times['stop']=time.monotonic()
            readers=[asyncio.create_task(read(proc.stdout)),asyncio.create_task(read(proc.stderr))]
            try:
                await asyncio.wait_for(started.wait(),4)
                await asyncio.wait_for(pong.wait(),.9) # reads must run while mic is producing
                await asyncio.wait_for(ended.wait(),3)
                await asyncio.sleep(.5)
                self.assertIn('stop',times,lines)
                self.assertLess(times['end']-times['stop'],1.5,lines)
                self.assertEqual(counts['after_end'],0)
                self.assertEqual(counts['after_stop'],0, 'Live microphone leaked past the stop boundary')
                self.assertLessEqual(counts['samples'],20800) # no microphone samples after release
                phases=[line for line in lines if line.startswith('PHASE ')]
                self.assertEqual(phases[:4],['PHASE listening','PHASE thinking','PHASE speaking','PHASE idle'])
                if not delay:self.assertGreaterEqual(counts['samples'],19000)
                if delay:self.assertTrue(any('uplink: discarded' in l for l in lines),lines)
                print(f'\n  uplink delay={delay}ms: end after {(times["end"]-times["stop"])*1000:.0f}ms; '
                      f'{counts["samples"]} samples, no audio past release',flush=True)
            finally:
                if proc.returncode is None:proc.terminate()
                await proc.wait();await asyncio.gather(*readers)
                discovery.close();await runner.cleanup()
                self.assertFalse(any('ERROR: AddressSanitizer' in l or 'runtime error:' in l for l in lines),lines)

    async def test_fast_voice_preserves_audio(self):await self.exercise(0)
    async def test_slow_voice_yields_and_seals_end(self):await self.exercise(80)


if __name__=='__main__':unittest.main()
