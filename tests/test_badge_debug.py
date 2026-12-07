"""USB debug integrity, bounds and rendering; no device required."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from scripts.badge_debug import Client, SCREEN_BYTES, decode_screen, png
from scripts.usb_bridge import Deframer, crc16, frame
from scripts.send_app_to_inbox import install
from scripts.gen_abi import load as load_abi

ROOT=Path(__file__).resolve().parents[1]


class InboxCapacity(unittest.TestCase):
    def test_full_app_uses_distinct_packet_numbers(self):
        limit = load_abi()["limits"]["script_code"]
        code = b"x" * limit
        digest = hashlib.sha256(code).hexdigest()
        packets = []

        class Receiver:
            response = b""

            def write(self, wire):
                Deframer(packets.append, self.fail_log).feed(wire)
                packet = packets[-1]
                seq = len(packets) - 1
                if packet[:2] != b"JL" or seq >= 255 or packet[3] != seq:
                    raise AssertionError("invalid import sequence")
                if crc16(packet[:-2]) != int.from_bytes(packet[-2:], "big"):
                    raise AssertionError("invalid import checksum")
                self.response = frame(b"R", packet[2], bytes([0 if packet[4:-2] else 1]), seq)

            @staticmethod
            def fail_log(line):
                raise AssertionError(line)

            @property
            def in_waiting(self):
                return len(self.response)

            def read(self, n):
                data, self.response = self.response[:n], self.response[n:]
                return data

        receiver = Receiver()
        self.assertEqual(install(receiver, "Sample", code), (1, digest))
        self.assertEqual(packets[0][4:-2], digest.encode() + b"Sample")
        self.assertEqual(b"".join(p[4:-2] for p in packets[1:]), code)
        self.assertEqual(packets[-1][4:-2], b"")
        with self.assertRaises(ValueError):
            install(None, "Oversize", code + b"x")


class Device:
    def __init__(self, data=b'{"panel":false}', fmt='json', fault=None):
        self.data, self.fmt, self.fault = data, fmt, fault
        self.buffer=bytearray()
        self.writes=0

    @property
    def in_waiting(self):
        return min(37,len(self.buffer))

    def write(self, wire):
        self.writes+=1
        frames=[]
        Deframer(frames.append,lambda _:None).feed(wire)
        cid=frames[0][2]
        h=dict(ok=True,protocol=1,format=self.fmt,bytes=len(self.data),sha256=hashlib.sha256(self.data).hexdigest())
        if self.fault=='size': h['bytes']=SCREEN_BYTES+1
        if self.fault=='hash': h['sha256']='0'*64
        if self.fault=='busy' or self.fault=='busy_once' and self.writes==1: h=dict(ok=False,error='debug busy')
        self.buffer.extend(frame(b'q',(cid%255)+1,json.dumps(h).encode())) # unrelated old reply
        self.buffer.extend(b'boot log\n'+frame(b'q',cid,json.dumps(h).encode()))
        for seq,start in enumerate(range(0,len(self.data),1024)):
            packet=frame(b'B',cid,self.data[start:start+1024],seq+(1 if self.fault=='sequence' else 0))
            if self.fault=='crc': packet=packet[:-3]+bytes([packet[-3]^1])+packet[-2:]
            self.buffer.extend(packet)
        self.buffer.extend(frame(b'B',cid,b'',(len(self.data)+1023)//1024))

    def read(self,n):
        data=bytes(self.buffer[:n]);del self.buffer[:n];return data


class DebugTests(unittest.TestCase):
    def test_framing_and_logs(self):
        device=Device();client=Client(device)
        self.assertEqual(client.status(),{'panel':False})
        self.assertIn(b'boot log',client.logs)
        self.assertEqual(device.writes,1)
        self.assertEqual(client.status(),{'panel':False})

    def test_full_screen_and_escapes(self):
        pixels=b'\xc0\xdb'*(360*360)
        self.assertEqual(Client(Device(pixels,'rgb565be')).request('screen'),('rgb565be',pixels))

    def test_fail_closed_without_replaying(self):
        for fault in ('size','hash','busy','sequence','crc'):
            with self.subTest(fault=fault):
                device=Device(fault=fault)
                with self.assertRaises(RuntimeError): Client(device).request('gesture')
                self.assertEqual(device.writes,1)

    def test_only_refused_reads_can_retry_once(self):
        dev=Device(fault='busy_once')
        self.assertEqual(Client(dev).status(),{'panel':False})
        self.assertEqual(dev.writes,2)
        for op,fault,n in [('status','busy',2),('status','hash',1),
                           ('wifi.join','busy_once',1),('gesture','busy_once',1)]:
            dev=Device(fault=fault)
            with self.assertRaises(RuntimeError):
                Client(dev).request(op)
            self.assertEqual(dev.writes,n)

    def test_gesture_bounds_before_send(self):
        device=Device();client=Client(device)
        for values in ((-1,0,1,1,100),(0,0,360,1,100),(0,0,0,0,5001),(0,0,0,0,0)):
            with self.assertRaises(ValueError): client.gesture(*values)
        self.assertEqual(device.writes,0)

    def test_rle_bounds_and_png(self):
        raw=b'\xf8\x00'*(360*360)
        runs=struct.pack('>H',65535)+b'\xf8\x00'+struct.pack('>H',64065)+b'\xf8\x00'
        self.assertEqual(decode_screen('rgb565be-rle',runs),raw)
        for broken in (runs[:-1],b'\0\0\0\0',runs+runs,runs[:4]):
            with self.assertRaises(ValueError): decode_screen('rgb565be-rle',broken)
        image=png(raw)
        self.assertEqual(image[:8],b'\x89PNG\r\n\x1a\n')
        offset=8;chunks={}
        while offset<len(image):
            n=struct.unpack('>I',image[offset:offset+4])[0]
            kind=image[offset+4:offset+8];data=image[offset+8:offset+8+n]
            self.assertEqual(zlib.crc32(kind+data),int.from_bytes(image[offset+8+n:offset+12+n],'big'))
            chunks[kind]=data;offset+=n+12
        rows=zlib.decompress(chunks[b'IDAT'])
        self.assertEqual(rows[1:5],b'\xff\x00\x00\x00')
        i=180*(360*4+1)+1+180*4
        self.assertEqual(rows[i:i+4],b'\xff\x00\x00\xff')

    def test_native_gesture_and_compression(self):
        source=r'''
#include "debug_gesture.h"
#include "debug_image.h"
#include <assert.h>
#include <string.h>
int main(void) {
  debug_gesture_t g={180,350,180,30,400}; int x,y;
  assert(debug_gesture_valid(&g));
  assert(debug_gesture_sample(&g,0,&x,&y) && x==180 && y==350);
  assert(debug_gesture_sample(&g,200,&x,&y) && y==190);
  assert(!debug_gesture_sample(&g,450,&x,&y) && y==30);
  g.x1=360; assert(!debug_gesture_valid(&g));
  unsigned char in[259200],out[259200]; memset(in,0xc0,sizeof in);
  size_t n=debug_image_rle(in,sizeof in,out);assert(n==8);
  assert(out[0]==255 && out[1]==255 && out[2]==0xc0 && out[3]==0xc0);
  for (unsigned i=0;i<sizeof in;i++) in[i]=(unsigned char)i;
  assert(debug_image_rle(in,sizeof in,out)==0);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'test.c').write_text(source)
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-I'+str(ROOT/'firmware/ear-voice/main'),str(p/'test.c'),'-o',str(p/'test')],check=True)
            subprocess.run([str(p/'test')],check=True)


if __name__=='__main__': unittest.main()
