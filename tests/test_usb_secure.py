import hashlib
import io
import ssl
import struct
import threading
import unittest
from functools import reduce
from operator import xor

from scripts.badge import image_ok
from scripts.usb_bridge import frame
from scripts.usb_identity import address, MARKER, SPACE, personalize, new_pair, tls_context
from scripts.usb_secure import SecurePort


class OwnerTests(unittest.TestCase):
    def test_image_contains_only_public_owner_identity(self):
        from cryptography.hazmat.primitives import serialization as enc
        pair = new_pair()
        tls_context(pair)
        header = bytearray(24)
        header[0], header[1], header[23] = 0xe9, 1, 1
        blank = MARKER.ljust(SPACE, b'\0')
        image = bytes(header) + struct.pack("<II",0,SPACE) + blank + bytes(15)
        image += bytes([reduce(xor,blank,0xef)])
        image += hashlib.sha256(image).digest()
        enrolled = personalize(image,pair)
        self.assertTrue(image_ok(enrolled))
        key=enc.load_pem_private_key(pair['host']['key'].encode(),password=None)
        self.assertNotIn(key.private_numbers().private_value.to_bytes(32,'big'),enrolled)
        self.assertIn(ssl.PEM_cert_to_DER_cert(pair['host']['cert']),enrolled)
        self.assertEqual(enrolled,personalize(image,pair))
        for invalid in (enrolled, image[:-3], image+b'trailer'):
            with self.assertRaises(ValueError):
                personalize(invalid,pair)

    def test_reconnect_after_truncated_packet(self):
        device=SecurePort.__new__(SecurePort)
        device.wire_id=b'\xdb\xc0'
        device.lock=threading.Lock()
        device.rx=ssl.MemoryBIO()
        device.partial=b''
        stream=(frame(b'E',5,b'old')[:-3]+frame(b'E',219,b'hello\xc0',192)+
                frame(b'q',1,b'plaintext')+frame(b'E',219,b'next',192))
        device.port=io.BytesIO(stream)
        device.port.in_waiting=1
        for _ in stream:
            device._receive()
        self.assertEqual(device.rx.read(),b'hello\xc0next')

    def test_a_write_never_holds_up_the_reader(self):
        # The badge cannot read while it sends; a reader waiting on a write left both sides waiting until
        # the badge cut a packet short (a corrupt packet, a dropped session). Writes queue for a writer
        # thread: write() returns while the port is still busy, and the frames go out in order.
        import time
        device=SecurePort.__new__(SecurePort)
        device.lock, device.write_lock = threading.Lock(), threading.Lock()
        device.tx=ssl.MemoryBIO()
        class TLS:
            def write(self, raw): device.tx.write(raw)
        device.tls=TLS()
        release, sent = threading.Event(), []
        def emit(data):
            release.wait(5)
            sent.append(data)
        device._emit=emit
        device._start_writer()
        t0=time.monotonic()
        device.write(frame(b'D',1,b'a large app'))
        device.write(frame(b'P',0))
        self.assertLess(time.monotonic()-t0, 0.5)
        self.assertEqual(sent, [])
        release.set()
        device.finish()
        self.assertEqual(b''.join(sent)[:5], frame(b'D',1,b'a large app')[1:6])
        self.assertEqual(len(sent), 3)                       # the app, the ping, and finish's X

    def test_suffix_is_not_an_identity(self):
        with self.assertRaises(ValueError):
            address("12:34")
        self.assertEqual(address("00:11:22:33:44:AA"),"0011223344aa")
