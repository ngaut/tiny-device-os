"""Every local tool shares the one USB reader in turn; Cloud bytes are never lost or injected."""
import hashlib
import json
from pathlib import Path
import queue
import socket
import tempfile
import threading
import time
import unittest
import unittest.mock
from unittest.mock import patch

from scripts.badge_usb import Client, connection
from scripts.usb_bridge import Bridge, Deframer, RestGate, crc16, frame
from scripts.badge_usb import transfer
from scripts.usb_debug_transport import DebugConnection, DebugPeer, DebugRelay, ReaderBusy, claim_reader, endpoint


def raw(wire):
    frames=[]
    Deframer(frames.append,lambda _:None).feed(wire)
    return frames[0]


class Cloud:
    def __init__(self): self.data=bytearray(); self.closed=False
    def sendall(self,data): self.data.extend(data)
    def close(self): self.closed=True


class DebugTransport(unittest.TestCase):
    def test_debugger_never_takes_port_between_bridge_sessions(self):
        # Nothing serves the socket: the tool starts an owner (which exits while the bridge
        # holds the reader) and reports busy. It never opens the serial port itself.
        port=self.port+'-reconnecting'
        with claim_reader(port), patch('scripts.badge_usb.target', return_value=port), \
             patch('scripts.usb_debug_transport.start_owner') as start:
            with self.assertRaises(ReaderBusy), connection('test', wait=0.2):
                self.fail("connected without an owner")
            start.assert_called_with(port)

    def test_tools_take_turns_instead_of_failing_busy(self):
        # Studio's mirror holds the reader for one short request; a command-line tool waits.
        import threading
        port=self.port+'-turns'
        held=threading.Event()
        def studio():
            with claim_reader(port):
                held.set()
                time.sleep(0.3)
        t=threading.Thread(target=studio); t.start()
        held.wait(2)
        with self.assertRaises(ReaderBusy), claim_reader(port):
            pass
        start=time.monotonic()
        with claim_reader(port, wait=3):
            self.assertGreater(time.monotonic()-start, 0.1)
        t.join()

    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.port=str(Path(self.directory.name)/'badge')
        self.requests=queue.Queue()
        owner=self
        class Serial:
            def write(self,data):
                request=raw(data)
                owner.requests.put(request)
                if owner.reply: owner.reply(request)
        class Log:
            def write(self,data): pass
            def flush(self): pass
        self.reply=None
        self.bridge=Bridge(Serial(),Log(),cloud='test')
        self.cloud=Cloud();self.bridge.sock=self.cloud;self.bridge.cid=7
        self.relay=DebugRelay(self.port,self.bridge.write,Deframer,frame,crc16,self.bridge)
        self.bridge.debug=self.relay
        self.addCleanup(self.relay.close)

    def client(self):
        device=DebugConnection(self.port)
        self.addCleanup(device.close)
        return device

    def response(self,cid,data,fmt='json'):
        head=dict(ok=True,protocol=1,format=fmt,bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
        self.bridge.on_frame(raw(frame(b'q',cid,json.dumps(head).encode())))
        for i,at in enumerate(range(0,len(data),1024)):
            self.bridge.on_frame(raw(frame(b'B',cid,data[at:at+1024],i)))
        self.bridge.on_frame(raw(frame(b'B',cid,b'',(len(data)+1023)//1024)))

    def test_screen_and_cloud_frames_are_both_complete(self):
        pixels=b'\xc0\xdb'*(360*360)
        expected=bytearray()
        def reply(request):
            cid=request[2]
            head=dict(ok=True,protocol=1,format='rgb565be',bytes=len(pixels),sha256=hashlib.sha256(pixels).hexdigest())
            self.bridge.on_frame(raw(frame(b'q',cid,json.dumps(head).encode())))
            for i,at in enumerate(range(0,len(pixels),1024)):
                cloud=b'TLS'+bytes([i%256]);expected.extend(cloud)
                self.bridge.on_frame(raw(frame(b'D',7,cloud,i)))
                self.bridge.on_log(b'debug screen in progress\n')
                self.bridge.on_frame(raw(frame(b'B',cid,pixels[at:at+1024],i)))
            self.bridge.on_frame(raw(frame(b'B',cid,b'',(len(pixels)+1023)//1024)))
        self.reply=reply
        client=Client(self.client())
        self.assertEqual(client.request('screen'),('rgb565be',pixels))
        self.assertEqual(self.cloud.data,expected)
        self.assertFalse(self.cloud.closed)
        self.assertEqual(self.bridge.rx_seq,(len(pixels)+1023)//1024)
        self.assertIn(b'debug screen in progress',client.logs)

    def test_busy_is_retried_by_the_owner_and_stale_replies_are_dropped(self):
        seen=[]
        def reply(request):
            cid=request[2];seen.append((cid,request[4:-2]))
            if len(seen)==1:      # refused before queueing: the badge never ran it
                threading.Thread(target=self.bridge.on_frame,
                                 args=(raw(frame(b'q',cid,b'{"ok":false,"error":"debug busy"}')),)).start()
            elif len(seen)==2:
                threading.Thread(target=self.response,args=(cid,b'{"released":true}')).start()
            else:
                self.response(seen[0][0],b'{"stale":true}')
                self.response(cid,b'{"panel":false}')
        self.reply=reply
        client=Client(self.client())
        client.gesture(1,1,1,1)
        self.assertEqual(seen[0],seen[1])           # the same request, sent again once
        self.assertEqual(client.status(),{'panel':False})
        self.assertNotEqual(seen[0][0],seen[2][0])
        self.assertFalse(self.cloud.closed)

    def test_tools_wait_in_turn_instead_of_failing(self):
        held=[]
        self.reply=lambda request: held.append(request)
        first,second=Client(self.client()),Client(self.client())
        results={}
        a=threading.Thread(target=lambda: results.setdefault('a',first.status()))
        a.start()
        deadline=time.monotonic()+2
        while not held and time.monotonic()<deadline: time.sleep(.01)
        b=threading.Thread(target=lambda: results.setdefault('b',second.request('screen')))
        b.start()
        time.sleep(.3)
        self.assertEqual(len(held),1)                # the second waits; it is not refused
        self.reply=lambda request: threading.Thread(
            target=self.response,args=(request[2],b'second')).start()
        self.response(held[0][2],b'{"first":true}')
        a.join(3); b.join(3)
        self.assertEqual(results,{'a':{'first':True},'b':('json',b'second')})

    def test_an_app_transfer_is_one_turn_with_its_own_acknowledgements(self):
        code=b'return 1\n'*400
        frames=[]
        def reply(request):
            frames.append(request)
            if request[1:2]==b'L':
                last=not request[4:-2]
                self.bridge.on_frame(raw(frame(b'R',request[2],bytes([9 if last else 0]),request[3])))
            else:
                self.response(request[2],b'{"after":true}')
        self.reply=reply
        installer,debugger=self.client(),Client(self.client())
        done=[]
        t=threading.Thread(target=lambda: done.append(transfer(installer,b'L',b'R',b'T',code)))
        t.start(); t.join(5)
        self.assertEqual(done[0][0],9)
        self.assertEqual({f[2] for f in frames},{frames[0][2]})   # one wire id for the whole transfer
        self.assertEqual(debugger.status(),{'after':True})

    def test_a_transfer_longer_than_255_frames_numbers_them_round_again(self):
        code=bytes(range(256))*1100                  # 281 600 bytes: 275 chunks and the empty frame that ends it
        numbers=[]
        def reply(request):
            numbers.append(request[3])
            last=not request[4:-2]
            self.bridge.on_frame(raw(frame(b'V',request[2],bytes([1 if last else 0]),request[3])))
        self.reply=reply
        done=[]
        t=threading.Thread(target=lambda: done.append(transfer(self.client(),b'U',b'V',b'JUI1',code)))
        t.start(); t.join(20)
        self.assertEqual(done[0][0],1)
        self.assertEqual(numbers,[0]+[(i-1)%255+1 for i in range(1,277)])     # 0 only starts it: never again
        self.assertEqual(numbers.count(0),1)

    def test_closing_mid_turn_frees_the_badge_for_others(self):
        self.reply=lambda request: None
        quitter=self.client()
        quitter.write(frame(b'Q',1,b'{"op":"status"}'))
        deadline=time.monotonic()+2
        while self.requests.empty() and time.monotonic()<deadline: time.sleep(.01)
        quitter.close()
        self.reply=lambda request: threading.Thread(target=self.response,args=(request[2],b'{"next":1}')).start()
        self.assertEqual(Client(self.client()).status(),{'next':1})

    def test_a_request_abandoned_in_the_queue_is_never_sent(self):
        held=[]
        self.reply=lambda request: held.append(request)
        first=Client(self.client())
        a=threading.Thread(target=lambda: first.status()); a.start()
        deadline=time.monotonic()+2
        while not held and time.monotonic()<deadline: time.sleep(.01)
        quitter=self.client()
        quitter.write(frame(b'Q',1,b'{"op":"gesture","x0":1,"y0":1,"x1":1,"y1":1,"duration_ms":80}'))
        time.sleep(.3)
        quitter.close()                              # gave up while waiting
        time.sleep(.3)
        self.response(held[0][2],b'{"done":1}')
        a.join(3)
        time.sleep(.3)
        self.assertEqual(len(held),1)                # the abandoned tap never reached the badge

    def test_relay_pause_lasts_until_the_tool_disconnects(self):
        device=self.client()
        device.control(b'relay-off')
        self.assertTrue(self.bridge.paused.is_set())
        self.bridge.on_frame(raw(frame(b'D',7,b'held back',0)))
        self.assertEqual(self.cloud.data,b'')
        device.close()
        deadline=time.monotonic()+2
        while self.bridge.paused.is_set() and time.monotonic()<deadline: time.sleep(.01)
        self.assertFalse(self.bridge.paused.is_set())

    def test_the_cloud_bridge_never_releases_its_port(self):
        with self.assertRaises(RuntimeError):
            self.client().control(b'hold',timeout=2)

    def test_debugger_cannot_inject_cloud_frames(self):
        device=self.client()
        device.write(frame(b'D',7,b'not TLS'))
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            try: device.read(1)
            except RuntimeError: break
        else: self.fail('invalid debug sender was not disconnected')
        self.assertEqual(self.cloud.data,b'')
        self.assertTrue(self.requests.empty())
        self.assertFalse(self.cloud.closed)

    def test_slow_debugger_is_bounded_and_does_not_close_cloud(self):
        a,b=socket.socketpair()
        self.addCleanup(b.close)
        peer=DebugPeer(a)
        for _ in range(513): peer.send(b'x'*1024)
        self.assertTrue(peer.closed.is_set())
        self.assertLessEqual(peer.out.qsize(),512)
        self.bridge.on_frame(raw(frame(b'D',7,b'Cloud still works',0)))
        self.assertEqual(self.cloud.data,b'Cloud still works')
        self.assertFalse(self.cloud.closed)

    def test_socket_is_private_and_removed_on_shutdown(self):
        self.assertEqual(Path(endpoint(self.port)).stat().st_mode & 0o777,0o600)
        self.relay.close()
        self.assertFalse(Path(endpoint(self.port)).exists())

    def test_debug_connection_uses_the_running_owner(self):
        self.reply=lambda request:self.response(request[2],b'{"online":true}')
        with patch('scripts.badge_usb.target',return_value=self.port), \
             patch('scripts.usb_debug_transport.start_owner') as start:
            with connection('A1:B2') as device:
                self.assertEqual(Client(device).status(),{'online':True})
            start.assert_not_called()



class OwnerRelaysCloud(unittest.TestCase):
    """usb_broker's owner: Cloud by default, tools in turn, one serial reader."""

    def setUp(self):
        from scripts.usb_broker import Owner
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        port=str(Path(self.directory.name)/'badge')
        class Log:
            def write(self,data): pass
            def flush(self): pass
        self.wire=queue.Queue()
        owner=self
        class Device:
            def write(self,data): owner.wire.put(raw(data))
        self.owner=Owner(port,Log(),None)
        self.addCleanup(self.owner.stop.set)
        self.owner.tools=DebugRelay(port,self.owner.write,Deframer,frame,crc16,self.owner)
        self.addCleanup(self.owner.tools.close)
        self.owner.device=Device()
        self.owner.checked.set()                          # (check_rest has its own test)

    def kinds(self,seconds):
        end,seen=time.monotonic()+seconds,[]
        while time.monotonic()<end:
            try: seen.append(self.wire.get(timeout=.05)[1:2])
            except queue.Empty: pass
        return seen

    def test_hellos_only_while_the_badge_is_ready_and_the_relay_runs(self):
        self.assertNotIn(b'H',self.kinds(.7))             # not authenticated yet
        self.owner.ready.set()
        self.assertIn(b'H',self.kinds(1.1))
        self.owner.relay(False)
        self.kinds(.1)
        self.assertNotIn(b'H',self.kinds(1.1))
        self.owner.relay(True)
        self.assertIn(b'H',self.kinds(1.1))
        self.assertEqual(self.owner.idle(),0)             # never exits while the badge is online

    def test_cloud_frames_go_to_the_relay_and_tool_replies_to_tools(self):
        cloud=Cloud(); self.owner.bridge.sock=cloud; self.owner.bridge.cid=7
        self.owner.on_frame(raw(frame(b'D',7,b'TLS bytes',0)))
        self.assertEqual(cloud.data,b'TLS bytes')
        with patch.object(self.owner.tools,'response') as response:
            self.owner.on_frame(raw(frame(b'q',3,b'{}')))
        response.assert_called_once()
        self.assertEqual(cloud.data,b'TLS bytes')
        self.owner.drop()
        self.assertTrue(cloud.closed)                      # unplugged: the Cloud stream ends


    def test_the_relay_sleeps_while_the_badge_rests_and_wakes_with_it(self):
        clock=[100.0]
        self.owner.bridge.rest=RestGate(grace=120,clock=lambda:clock[0])
        cloud=Cloud(); self.owner.bridge.sock=cloud; self.owner.bridge.cid=7
        self.owner.ready.set()
        self.owner.on_log(b'I (5) jarvis: [shell] standby: scr')
        self.owner.on_log(b'een off\r\nI (6) kernel: cpu: busy 3% / 1%\r\n')   # a line split across reads
        self.assertIn(b'H',self.kinds(1.1))                # resting, but only for a moment
        clock[0]+=121
        self.kinds(.6)
        self.assertNotIn(b'H',self.kinds(1.1))             # long at rest: as if unplugged
        self.assertTrue(cloud.closed)                      # nothing keeps Jarvis Cloud running
        self.owner.on_frame(raw(frame(b'O',8)))            # a stale open is not relayed
        self.assertIsNone(self.owner.bridge.sock)
        self.owner.on_log(b'I (7) jarvis: [shell] standby: screen on\n')
        self.assertIn(b'H',self.kinds(1.1))                # touched: back at the next hello

    def test_a_reminder_due_soon_opens_the_relay_of_a_resting_badge(self):
        clock=[100.0]
        self.owner.bridge.rest=RestGate(grace=120,clock=lambda:clock[0])
        self.owner.ready.set()
        self.owner.on_log(b'standby: screen off\n')
        clock[0]+=121
        self.kinds(.6)
        self.assertNotIn(b'H',self.kinds(1.1))
        self.owner.on_log(b'I (9) jarvis: [shell] standby: link wanted\n')
        self.assertIn(b'H',self.kinds(1.1))                # Jarvis can say it, the screen still off
        clock[0]+=121
        self.kinds(.6)
        self.assertNotIn(b'H',self.kinds(1.1))             # and it sleeps again after

    def test_a_badge_found_resting_sleeps_at_once(self):
        self.owner.checked.clear()
        self.owner.ready.set()
        self.assertNotIn(b'H',self.kinds(.7))              # no hello before the screen is known
        self.owner.check_rest(lambda:{'backlight':0})
        self.assertNotIn(b'H',self.kinds(1.1))
        self.owner.on_log(b'standby: screen on\n')
        self.assertIn(b'H',self.kinds(1.1))

    def test_a_booting_badge_is_not_resting(self):
        self.owner.checked.clear()
        self.owner.ready.set()
        self.owner.check_rest(lambda:{'backlight':0,'uptime_ms':2878})   # dark while it boots
        self.assertIn(b'H',self.kinds(1.1))
        self.owner.checked.clear()
        self.owner.check_rest(lambda:{'backlight':0,'uptime_ms':60000})  # dark after a rest
        self.assertNotIn(b'H',self.kinds(1.1))
        from scripts import usb_broker
        shell = (Path(__file__).resolve().parents[1] / 'badge_scripts/lib/shell.lua').read_text()
        self.assertIn(f'local REST_MS, last_use, resting = {usb_broker.REST_MS},', shell)

    def test_an_unknown_screen_relays_as_before(self):
        self.owner.checked.clear()
        self.owner.ready.set()
        def ask(): raise TimeoutError('no answer')
        self.owner.check_rest(ask)
        self.assertIn(b'H',self.kinds(1.1))
        self.owner.drop()                                  # a replugged badge is asked again
        self.assertFalse(self.owner.checked.is_set())

    def test_a_session_that_dropped_awake_rejoins_without_asking(self):
        asked = []
        self.owner.check_rest = lambda ask=None: asked.append(1)
        self.owner.drop()                                  # (awake, a device): a corrupt packet, say
        self.owner.after_connect()
        self.assertTrue(self.owner.checked.is_set())       # hellos at once, not after the question
        self.assertEqual(asked, [])
        self.owner.checked.clear()
        self.owner.after_connect()                         # a later connect (no recent drop) asks
        self.assertEqual(asked, [1])


class KeepOnline(unittest.TestCase):
    """Studio and the login item keep an owner (and so the Cloud relay) for a plugged-in badge."""

    def loop_once(self, served):
        from scripts import badge_usb
        class Stop(Exception): pass
        def connect(port):
            if not served: raise FileNotFoundError(port)
            return unittest.mock.Mock()
        with patch.object(badge_usb, 'target', return_value='/dev/cu.test'), \
             patch.object(badge_usb, 'DebugConnection', side_effect=connect), \
             patch.object(badge_usb, 'start_owner') as start, \
             patch.object(badge_usb.time, 'sleep', side_effect=Stop):
            with self.assertRaises(Stop):
                badge_usb.keep_online('b9f4')
        return start

    def test_starts_an_owner_only_when_nothing_serves_the_badge(self):
        self.loop_once(False).assert_called_once_with('/dev/cu.test')
        self.loop_once(True).assert_not_called()

    def test_login_item_runs_the_loop_from_this_checkout(self):
        from scripts.usb_login import LABEL, ROOT, plist
        p = plist('/venv/python', 'b9f4')
        self.assertEqual(p['Label'], LABEL)
        self.assertEqual(p['ProgramArguments'], ['/venv/python', '-m', 'scripts.badge_usb', 'keep-online', '--badge', 'b9f4'])
        self.assertEqual(p['WorkingDirectory'], str(ROOT))
        self.assertTrue(p['KeepAlive'] and p['RunAtLoad'])

if __name__=='__main__': unittest.main()
