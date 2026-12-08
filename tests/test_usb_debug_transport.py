"""Debug replies, logs and Cloud bytes share one serial reader without losses."""
import hashlib
import json
from pathlib import Path
import queue
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts.badge_debug import Client, connection
from scripts.usb_bridge import Bridge, Deframer, crc16, frame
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
        port=self.port+'-reconnecting'
        with claim_reader(port), patch('scripts.badge_debug.target', return_value=port), \
             patch('scripts.badge_debug.exclusive_connection') as direct:
            with self.assertRaises(ReaderBusy), connection('test', wait=0.2):
                self.fail("opened a second serial reader")
            direct.assert_not_called()
        with claim_reader(port):
            pass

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
        self.bridge=Bridge(Serial(),('test',443),Log())
        self.cloud=Cloud();self.bridge.sock=self.cloud;self.bridge.cid=7
        self.relay=DebugRelay(self.port,self.bridge.write,Deframer,frame,crc16)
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

    def test_sequential_requests_errors_and_stale_replies(self):
        cids=[]
        def reply(request):
            cid=request[2];cids.append(cid)
            if len(cids)==1:
                self.bridge.on_frame(raw(frame(b'q',cid,b'{"ok":false,"error":"debug busy"}')))
            else:
                self.response(cids[0],b'{"stale":true}')
                self.response(cid,b'{"panel":false}')
        self.reply=reply
        client=Client(self.client())
        # Snapshots retry an explicit busy response. A gesture must never replay.
        with self.assertRaisesRegex(RuntimeError,'debug busy'): client.gesture(1,1,1,1)
        self.assertEqual(len(cids),1)
        self.assertEqual(client.status(),{'panel':False})
        self.assertNotEqual(cids[0],cids[1])
        self.assertFalse(self.cloud.closed)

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

    def test_debug_connection_uses_relay_without_exclusive_serial_access(self):
        self.reply=lambda request:self.response(request[2],b'{"online":true}')
        with patch('scripts.badge_debug.target',return_value=self.port), \
             patch('scripts.badge_debug.exclusive_connection') as exclusive:
            with connection('A1:B2') as device:
                self.assertEqual(Client(device).status(),{'online':True})
            exclusive.assert_not_called()


if __name__=='__main__': unittest.main()
