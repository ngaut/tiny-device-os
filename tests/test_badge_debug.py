"""USB debug integrity, bounds and rendering; no device required."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from scripts.finger import finger_path, validate
from scripts.badge_screen import SCREEN_BYTES, decode_screen, png
from scripts.badge_usb import Client
from scripts.usb_bridge import Deframer, crc16, frame
from scripts.send_app_to_inbox import install, kept_app, replace
from scripts.gen_abi import load as load_abi

ROOT=Path(__file__).resolve().parents[1]


class FingerTraces(unittest.TestCase):
    def test_seeded_roll_dwell_and_curved_swipe(self):
        for profile in ("tap", "careful", "swipe"):
            args = dict(profile=profile, end=(245, 220) if profile == "swipe" else None)
            path = finger_path(140, 120, seed=5, **args)
            self.assertEqual(path, finger_path(140, 120, seed=5, **args))
            self.assertNotEqual(path, finger_path(140, 120, seed=11, **args))
            self.assertNotEqual(path[0][1:], [140, 120])
            self.assertTrue(any(a[1:] == b[1:] for a,b in zip(path,path[1:])))
            if profile == "careful":
                self.assertGreater(path[-1][0], 600)
            if profile == "swipe":
                self.assertGreater(len(path), 4)

    def test_invalid_intermediate_points_and_edges(self):
        for mid in ([0,120,130], [300,120,130], [50,-1,140], [50,130,360], [50,True,125]):
            with self.assertRaises(ValueError):
                validate([[0,120,140],mid,[200,120,140]])
        with self.assertRaises(ValueError):
            finger_path(359,359,seed=5)
        with self.assertRaisesRegex(ValueError, "round display"):
            finger_path(20,20,seed=5)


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


    def replace_with(self, final):
        code = b"return {}\n" * 300
        packets = []

        class Receiver:
            response = b""

            def write(self, wire):
                Deframer(packets.append, lambda line: None).feed(wire)
                packet, seq = packets[-1], len(packets) - 1
                if packet[:2] != b"JW" or packet[3] != seq:
                    raise AssertionError("invalid replace sequence")
                self.response = frame(b"R", packet[2], bytes([0 if packet[4:-2] else final]), seq)

            @property
            def in_waiting(self):
                return len(self.response)

            def read(self, n):
                data, self.response = self.response[:n], self.response[n:]
                return data

        old = "a" * 64
        result = replace(Receiver(), {"slot": 7, "id": old}, code, wait=0)
        self.assertEqual(packets[0][4:-2], hashlib.sha256(code).hexdigest().encode() + old.encode())
        self.assertEqual(b"".join(p[4:-2] for p in packets[1:]), code)
        return result

    def test_replace_names_the_old_identity_and_checks_the_slot(self):
        self.assertEqual(self.replace_with(7)[0], 7)
        for status, words in ((253, "no longer in Kept"), (254, "busy"), (252, "Inbox or Trash"), (3, "expected #7")):
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, words):
                self.replace_with(status)

    def test_replace_picks_one_kept_usb_app(self):
        apps = [dict(slot=1, folder=1, id="1" * 64, title=["Jade"], name=""),
                dict(slot=2, folder=0, id="2" * 64, title=["Jade"], name=""),
                dict(slot=3, folder=1, id="3" * 64, title=["Old"], name="Board"),
                dict(slot=65, folder=1, id="", title=[], name="")]
        self.assertEqual(kept_app(apps, "Jade")["slot"], 1)       # Inbox copies never count
        self.assertEqual(kept_app(apps, "Board")["slot"], 3)      # the name given on the badge
        self.assertEqual(kept_app(apps, "anything", 3)["slot"], 3)
        with self.assertRaisesRegex(ValueError, "#1 Jade, #3 Board"):
            kept_app(apps, "Missing")
        with self.assertRaisesRegex(ValueError, "not a Kept app"):
            kept_app(apps, "x", 65)
        twice = apps + [dict(slot=4, folder=1, id="4" * 64, title=["Jade"], name="")]
        with self.assertRaisesRegex(ValueError, "Several"):
            kept_app(twice, "Jade")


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

    def test_key_presses_checked_before_send(self):
        # The debug key goes through the physical key's rules on the badge; nothing malformed is sent.
        device=Device();client=Client(device)
        for ms in ([], [80, 120], [10], [80, 120, 5000], [80]*9, ["80"]):
            with self.assertRaises(ValueError): client.key(ms)
        self.assertEqual(device.writes,0)
        self.assertEqual(Client.KEY_PRESSES['double'],[80,120,80])      # Home: a double click

    def test_made_up_moves_and_mic_levels_are_named_before_send(self):
        # move feeds a gesture motion the shell's detector sees; mic a level mic_level() reads.
        import argparse
        from scripts.badge_debug import add_commands, MOVES
        parser=argparse.ArgumentParser(); add_commands(parser.add_subparsers(dest='command'))
        self.assertEqual(parser.parse_args(['move','face_down']).name,'face_down')
        self.assertEqual(set(MOVES),{'shake','tilt_left','tilt_right','tip_forward','tip_back','face_down'})
        with self.assertRaises(SystemExit): parser.parse_args(['move','spin'])
        args=parser.parse_args(['mic','85'])
        self.assertEqual((args.level,args.ms),(85,150))
        source=(ROOT/'firmware/ear-voice/main/lua_runtime.c').read_text()
        for name in MOVES: self.assertIn(f'"{name}"',source)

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
#include "debug_touch_capture.h"
#include "debug_image.h"
#include <assert.h>
#include <string.h>
int main(void) {
  touch_capture_t c={0}; touch_batch_t batch;
  touch_append(&c,10,TOUCH_DOWN,1,2); assert(!c.total);
  assert(!touch_batch(&c,11,"start",7,0,&batch));
  touch_append(&c,12,TOUCH_UP,2,3); assert(!c.total);
  touch_append(&c,13,TOUCH_DOWN,120,145);
  for (int i=0;i<98;i++) touch_append(&c,14+i,TOUCH_MOVE,121+i,146);
  touch_append(&c,114,TOUCH_CANCEL,219,146);
  assert(!touch_batch(&c,116,"read",7,0,&batch));
  assert(batch.lost==4 && batch.first==5 && batch.count==96 && batch.total==100);
  assert(batch.samples[95].phase==TOUCH_CANCEL && batch.samples[95].ms==103);
  assert(touch_batch(&c,117,"start",8,0,&batch));
  assert(!touch_batch(&c,118,"stop",7,100,&batch) && !c.session && !c.total);
  assert(!touch_batch(&c,120,"start",8,0,&batch));
  touch_append(&c,121,TOUCH_DOWN,90,90);
  assert(touch_batch(&c,121+TOUCH_LEASE_MS,"read",8,0,&batch));
  debug_gesture_t g={2,{{0,180,350},{400,180,30}}}; int x,y;
  assert(debug_gesture_valid(&g));
  assert(debug_gesture_sample(&g,0,&x,&y) && x==180 && y==350);
  assert(debug_gesture_sample(&g,200,&x,&y) && y==190);
  assert(!debug_gesture_sample(&g,450,&x,&y) && y==30);
  g=(debug_gesture_t){4,{{0,40,80},{80,65,92},{230,65,92},{320,42,78}}};
  assert(debug_gesture_valid(&g));
  assert(debug_gesture_sample(&g,155,&x,&y) && x==65 && y==92);
  assert(!debug_gesture_sample(&g,320,&x,&y) && x==42 && y==78);
  g.points[1].ms=0; assert(!debug_gesture_valid(&g)); g.points[1].ms=80;
  g.points[1].x=360; assert(!debug_gesture_valid(&g));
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
