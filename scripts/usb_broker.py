"""The one process that owns a badge's USB reader, started on demand by any tool.

It relays Jarvis for the badge, as usb_bridge.py does: both this Mac's own Jarvis and Jarvis
Cloud through the Mac's internet (the badge verifies TLS and Cloud identity end to end; the Mac
carries encrypted bytes). The badge picks one by its own setting (Settings → Jarvis). And it
serves every local tool in turn through a private socket: Studio's mirror, badge_debug, app and
UI installs. Tools start it (usb_debug_transport.open_channel); it is not meant to be run by hand.

It stays while the badge is plugged in, and exits when the badge has been gone for a minute,
or when usb_bridge.py asks for the port ("yield", to watch the relay in a terminal). With
--no-relay it only serves tools and exits after a minute without them. "hold" releases the port
while flashing; it reopens when the holder disconnects. "relay-off" pauses the relay for tests.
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
    from .usb_bridge import CLOUD_HOST, Bridge, Deframer, RollingLog, crc16, frame, jarvis_addr
    from .usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader
else:
    from usb_bridge import CLOUD_HOST, Bridge, Deframer, RollingLog, crc16, frame, jarvis_addr
    from usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDLE_SECONDS = 60
REST_MS = 30_000                  # shell.lua rests the screen after this much idle time


class Owner:
    def __init__(self, port, log, open_secure, relay=True):
        self.port, self.log, self.open_secure = port, log, open_secure
        self.device = None
        self.wlock = threading.Lock()
        self.held = threading.Event()
        self.ready = threading.Event()   # requests wait for this, not fail, while the badge reconnects
        self.checked = threading.Event() # whether the badge was already resting is known
        self.awake_drop = None           # when a session with an awake badge dropped (monotonic), or None
        self.stop = threading.Event()
        self.tools = None                # the DebugRelay serving local tools
        # The relay: the bridge's own code, writing through this owner. Never decrypts Cloud bytes.
        self.bridge = Bridge(self, log, local=jarvis_addr(None), cloud=CLOUD_HOST) if relay else None
        if self.bridge:
            threading.Thread(target=self.hello, daemon=True).start()

    def hello(self):
        """Advertise the routes twice a second while the badge is here, awake and not paused."""
        while not self.stop.wait(0.5):
            if self.ready.is_set() and self.checked.is_set() and self.bridge.relaying():
                try:
                    self.write(frame(b'H', 0, self.bridge.hello_data))
                except OSError:
                    pass

    def relay(self, on):
        if self.bridge:
            self.bridge.relay(on)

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
                self.bridge.rest.resting(already=True)
        except Exception as err:          # the badge left: relay as before
            self.bridge.say(f"could not ask whether the badge rests ({err})")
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
        if self.bridge:
            awake = self.device is not None and self.bridge.rest.since is None
            self.awake_drop = time.monotonic() if awake else None
            self.bridge.rest.awake()
            self.bridge.close_tcp(tell=False, reason='badge disconnected')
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
        if self.bridge:
            self.bridge.rest.feed(data)
        self.log.write(data.decode(errors='replace'))
        self.log.flush()

    def on_frame(self, f):
        if f[1:2] in (b'q', b'B', b'R', b'V'):
            self.tools.response(f)
        elif self.bridge:
            self.bridge.on_frame(f)

    def idle(self):
        """Seconds without tools, or 0 while relaying Cloud (the badge stays online)."""
        return 0 if self.bridge else self.tools.idle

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
        self.after_connect()
        return True

    # A session that dropped moments ago with the badge awake comes back awake: no need to ask its
    # screen first (if it rests later, its standby line comes as ever). The question waited behind the
    # screen mirror's frames, and the badge stayed off Jarvis 10 s after every drop.
    REJOIN_S = 20

    def after_connect(self):
        if not self.bridge:
            return
        if self.awake_drop is not None and time.monotonic() - self.awake_drop < self.REJOIN_S:
            self.checked.set()
        else:
            threading.Thread(target=self.check_rest, daemon=True).start()
        self.awake_drop = None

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
                except (OSError, serial.SerialException, ValueError) as err:
                    # Say why: a dropped session takes the badge's Jarvis link and its log with it,
                    # so the badge itself cannot report this.
                    print(f'{time.strftime("%H:%M:%S")} USB session dropped: {type(err).__name__}: {err}', flush=True)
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
    ap.add_argument('--no-relay', action='store_true', help='serve local tools only')
    args = ap.parse_args()
    port = args.port
    os.makedirs(os.path.join(ROOT, 'logs'), exist_ok=True)
    log = RollingLog(os.path.join(ROOT, 'logs', 'badge_usb.log'), 4 * 1024 * 1024)
    try:
        with claim_reader(port, wait=10):          # an older tool between its requests
            owner = Owner(port, log, open_secure, relay=not args.no_relay)
            owner.tools = DebugRelay(port, owner.write, Deframer, frame, crc16, owner)
            print(f'{time.strftime("%H:%M:%S")} USB owner for {port}' +
                  (f', relaying Jarvis (this Mac and Cloud, {CLOUD_HOST})' if owner.bridge else ''), flush=True)
            try:
                owner.run()
            finally:
                owner.stop.set()
                if owner.bridge:
                    owner.bridge.alive = False
                    owner.bridge.close_tcp(tell=True)
                owner.tools.close()
    except (ReaderBusy, RuntimeError):
        return            # the bridge or another owner already serves this port


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
