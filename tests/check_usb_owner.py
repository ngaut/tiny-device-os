"""Hardware checks. Stop the bridge first. No settings or app writes."""
import argparse
import json
import ssl
import subprocess
import time
import serial
from serial.tools.list_ports import comports
from scripts.badge_screen import decode_screen
from scripts.badge_usb import Client, target
from scripts.usb_bridge import frame
from scripts.usb_identity import keychain, new_pair
from scripts.usb_secure import SecurePort


def check(suffix):
    port=target(suffix)
    mac,=[p.serial_number for p in comports() if p.device==port]
    if subprocess.run(['lsof','-t',port],capture_output=True).stdout:
        raise RuntimeError('Close the serial monitor and bridge first')
    pair=keychain(mac)
    with serial.Serial(port,115200,timeout=.05,write_timeout=3) as dev:
        def trusted():
            return Client(SecurePort(dev,pair))

        def quiet(seconds):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                assert not dev.read(dev.in_waiting or 1), "Unexpected unlocked output"

        def plaintext():
            for op in ['status','screen','gesture','motion.tilt','wifi.scan','wifi.join','network.probe','jarvis.host']:
                payload=dict(op=op)
                if op=='jarvis.host':
                    payload.update(host='')
                if op=='gesture':
                    payload.update(x0=180,y0=8,x1=180,y1=185,duration_ms=200)
                if op=='motion.tilt':
                    payload.update(pitch=30,roll=30,ms=300)
                dev.write(frame(b'Q',17,json.dumps(payload).encode()))
            # Valid upload headers only. Never send a payload or a commit.
            for kind,title in [(b'L',b'test'),(b'U',b'JUI1')]:
                dev.write(frame(kind,17,b'0'*64+title))
            dev.write(frame(b'H',0,b'local tls:tiny-device-os.vercel.app'))

        client=trusted()
        before=client.status()
        assert before['usb_security']=='mutual TLS'
        print('Trusted Mac authenticated',before['firmware_elf_sha256'],flush=True)
        client.device.finish()
        time.sleep(.25)
        dev.reset_input_buffer()
        plaintext()
        quiet(2.5)
        print('Plaintext debug, control, uploads, relay and logs blocked',flush=True)

        class Attempt(SecurePort):
            def _emit(self, data):
                transcript.extend(data)
                super()._emit(data)

        for label,host in [('missing',None),('unrelated',new_pair()['host'])]:
            time.sleep(.6)
            transcript=bytearray()
            try:
                Attempt(dev,dict(pair,host=host))
            except (ssl.SSLError, TimeoutError) as e:
                # Some mbedTLS errors end silently. Verify that the client
                # reached Certificate, so a dead cable cannot pass this test.
                expected=ssl.PEM_cert_to_DER_cert(host['cert']) if host else bytes.fromhex('0b000003000000')
                assert expected in transcript, 'No client certificate exchange'
                print(label,'client certificate refused:',type(e).__name__,flush=True)
            else:
                raise AssertionError('Unauthorized handshake completed')
            plaintext()
            quiet(1)
        time.sleep(.6)
        client=trusted()
        status=client.status()
        for field in ('apps','ui_hashes','panel','active_slot','app_taps_queued'):
            assert before[field]==status[field],field
        assert len(decode_screen(*client.request('screen')))==259200
        plaintext()
        assert client.status()['panel']==before['panel']

        # Replay an authenticated record. TLS must invalidate the session.
        captured=[]
        send=client.device._emit
        def capture(record):
            captured.append(record)
            send(record)
        client.device._emit=capture
        client.status()
        send(captured[0])
        time.sleep(.3)
        dev.reset_input_buffer()
        client.device.write(frame(b'Q',17,b'{"op":"status"}'))
        quiet(1)
        print('Replay killed the session. Testing reconnects.',flush=True)
        for _ in range(4):
            client=trusted()
            status=client.status()
            client.device.finish()
        assert status['uptime_ms']>before['uptime_ms']
        print('Rapid reconnects passed. Wi-Fi',status['wifi']['status'],
              'Cloud',status['cloud_link'],status['link_detail'] if status['cloud_link']==4 else '',
              'Battery mV',status.get('battery_mv'),flush=True)
        return status


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--badge',required=True)
    check(p.parse_args().badge)
