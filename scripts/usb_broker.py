"""The one process that owns a badge's USB reader, started on demand by any tool.

It relays Jarvis Cloud through the Mac's internet by default, as `usb_bridge.py --cloud` does:
the badge verifies TLS and Cloud identity end to end; the Mac carries encrypted bytes. And it
serves every local tool in turn through a private socket: Studio's mirror, badge_debug, app and
UI installs. Tools start it (usb_debug_transport.open_channel); it is not meant to be run by hand.

It stays while the badge is plugged in, and exits when the badge has been gone for a minute,
or when usb_bridge.py asks for the port ("yield", e.g. for a local Jarvis). With --no-cloud it
only serves tools and exits after a minute without them. "hold" releases the port while
flashing; it reopens when the holder disconnects. "relay-off" pauses the Cloud relay for tests.
The relay also sleeps while the badge rests (usb_bridge.RestGate), so an unused badge does not
keep Jarvis Cloud running.
"""
import argparse
import os
import sys
import threading
import time

import serial

if __package__:
    from .usb_bridge import CLOUD_HOST, Bridge, Deframer, RollingLog, crc16, frame
    from .usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader
else:
    from usb_bridge import CLOUD_HOST, Bridge, Deframer, RollingLog, crc16, frame
    from usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDLE_SECONDS = 60
REST_MS = 30_000                  # shell.lua rests the screen after this much idle time


class Owner:
    def __init__(self, port, log, open_secure, cloud=CLOUD_HOST):
        self.port, self.log, self.open_secure = port, log, open_secure
        self.device = None
        self.wlock = threading.Lock()
        self.held = threading.Event()
        self.ready = threading.Event()   # requests wait for this, not fail, while the badge reconnects
        self.checked = threading.Event() # whether the badge was already resting is known
        self.stop = threading.Event()
        self.tools = None                # the DebugRelay serving local tools
        # The Cloud relay: the bridge's own code, writing through this owner. Never decrypts.
        self.cloud = Bridge(self, (cloud, 443), log, cloud) if cloud else None
        if self.cloud:
            threading.Thread(target=self.hello, daemon=True).start()

    def hello(self):
        """Advertise the Cloud tunnel twice a second while the badge is here, awake and not paused."""
        while not self.stop.wait(0.5):
            if self.ready.is_set() and self.checked.is_set() and self.cloud.relaying():
                try:
                    self.write(frame(b'H', 0, self.cloud.hello_data))
                except OSError:
                    pass

    def relay(self, on):
        if self.cloud:
            self.cloud.relay(on)

    def check_rest(self, ask=None):
        """A badge already resting logs no new standby line: ask its screen before the first hello."""
        try:
            if ask is None:
                if __package__:
                    from .badge_usb import Client
                else:
                    from badge_usb import Client
                def ask():
                    conn = DebugConnection(self.port)
                    try:
                        return Client(conn, timeout=20).status()
                    finally:
                        conn.close()
            status = ask()
            # A booting badge's screen is dark too, and it logs no "screen on" when the shell
            # lights it: only a badge up longer than the shell's rest delay can be resting.
            if status.get('backlight') == 0 and status.get('uptime_ms', REST_MS) >= REST_MS:
                self.cloud.rest.resting(already=True)
        except Exception as err:          # older firmware, or the badge left: relay as before
            self.cloud.say(f"could not ask whether the badge rests ({err})")
        finally:
            self.checked.set()

    # hooks the relay calls
    def hold(self, on):
        if on:
            self.held.set()
            self.drop()
        else:
            self.held.clear()

    def quit(self, _):
        self.stop.set()
        self.drop()

    def write(self, data):
        with self.wlock:
            if self.device is None:
                raise OSError('badge not connected')
            self.device.write(data)

    def drop(self):
        self.ready.clear()
        self.checked.clear()
        if self.cloud:
            self.cloud.rest.awake()
            self.cloud.close_tcp(tell=False, reason='badge disconnected')
        with self.wlock:
            device, self.device = self.device, None
        if device:
            try:
                device.finish()
            except Exception:
                pass
            try:
                device.port.close()
            except Exception:
                pass

    def on_log(self, data):
        self.tools.log(data)
        if self.cloud:
            self.cloud.rest.feed(data)
        self.log.write(data.decode(errors='replace'))
        self.log.flush()

    def on_frame(self, f):
        if f[1:2] in (b'q', b'B', b'R', b'V'):
            self.tools.response(f)
        elif self.cloud:
            self.cloud.on_frame(f)

    def idle(self):
        """Seconds without tools, or 0 while relaying Cloud (the badge stays online)."""
        return 0 if self.cloud else self.tools.idle

    def connect(self):
        if not os.path.exists(self.port):
            return False
        try:
            ser = serial.Serial(self.port, 115200, timeout=0.05, write_timeout=3)
        except (OSError, serial.SerialException):
            return False
        try:
            device = self.open_secure(ser)
        except (OSError, ValueError) as err:
            ser.close()
            print(f'USB locked: {err}', flush=True)
            return False
        with self.wlock:
            self.device = device
        self.ready.set()
        if self.cloud:
            threading.Thread(target=self.check_rest, daemon=True).start()
        return True

    def run(self):
        absent_since = None
        while not self.stop.is_set():
            idle = self.idle()
            if idle and idle > IDLE_SECONDS:
                break
            if self.held.is_set() or (self.device is None and not self.connect()):
                absent_since = absent_since or time.monotonic()
                if not self.held.is_set() and time.monotonic() - absent_since > IDLE_SECONDS:
                    break
                time.sleep(0.5)
                continue
            absent_since = None
            decoder = Deframer(self.on_frame, self.on_log)
            while not self.stop.is_set() and not self.held.is_set():
                device = self.device
                if device is None:
                    break
                try:
                    data = device.read(device.in_waiting or 1)
                except (OSError, serial.SerialException, ValueError):
                    self.drop()
                    break
                if data:
                    decoder.feed(data)
                elif self.idle() and self.idle() > IDLE_SECONDS:
                    self.stop.set()
        self.drop()


def main():
    if __package__:
        from .usb_secure import open_secure
    else:
        from usb_secure import open_secure
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--port', required=True)
    ap.add_argument('--no-cloud', action='store_true', help='serve local tools only')
    args = ap.parse_args()
    port = args.port
    os.makedirs(os.path.join(ROOT, 'logs'), exist_ok=True)
    log = RollingLog(os.path.join(ROOT, 'logs', 'badge_usb.log'), 4 * 1024 * 1024)
    try:
        with claim_reader(port, wait=10):          # an older tool between its requests
            owner = Owner(port, log, open_secure, None if args.no_cloud else CLOUD_HOST)
            owner.tools = DebugRelay(port, owner.write, Deframer, frame, crc16, owner)
            print(f'{time.strftime("%H:%M:%S")} USB owner for {port}' +
                  (f', relaying Jarvis Cloud ({CLOUD_HOST})' if owner.cloud else ''), flush=True)
            try:
                owner.run()
            finally:
                owner.stop.set()
                if owner.cloud:
                    owner.cloud.alive = False
                    owner.cloud.close_tcp(tell=True)
                owner.tools.close()
    except (ReaderBusy, RuntimeError):
        return            # the bridge or another owner already serves this port


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
