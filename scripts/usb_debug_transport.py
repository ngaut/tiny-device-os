"""Local debug channel owned by the USB bridge, never a second serial reader."""
import binascii
import hashlib
from contextlib import contextmanager
import fcntl
import json
import os
import queue
import select
import socket
import stat
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def frame_control(word):
    raw = b'JY\x01\x00' + word
    raw += binascii.crc_hqx(raw, 0xFFFF).to_bytes(2, 'big')
    return b'\xc0' + raw.replace(b'\xdb', b'\xdb\xdd').replace(b'\xc0', b'\xdb\xdc') + b'\xc0'


def endpoint(port):
    digest = hashlib.sha256(os.path.realpath(port).encode()).hexdigest()[:16]
    return f'/tmp/jarvis-debug-{os.getuid()}/{digest}.sock'


def private_directory(path):
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    info = os.lstat(directory)
    if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        raise RuntimeError('USB debug directory must be private to this user')


class BridgeClosed(RuntimeError):
    """The bridge dropped this request: busy, paused by an installer, or restarting."""


class ReaderBusy(RuntimeError):
    pass


@contextmanager
def claim_reader(port, wait=0.0):
    """Reserve the reader across TLS reconnects, even while no socket exists.

    Waits up to `wait` seconds for another tool (Studio's mirror, a capture) to finish its
    turn. Nothing has been sent while waiting, so taking turns never repeats a request."""
    path = endpoint(port) + '.lock'
    private_directory(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ReaderBusy('USB reader busy or bridge reconnecting. Try again shortly.') from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)  # Keep the inode stable for other processes.


class DebugPeer:
    def __init__(self, sock):
        self.sock = sock
        self.sock.settimeout(.5)
        self.out = queue.Queue(maxsize=512)
        self.closed = threading.Event()
        self.pending = None

    def close(self):
        self.closed.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def gone(self):
        """The client hung up (gave up waiting). Peeks only: queued request bytes stay unread."""
        if self.closed.is_set():
            return True
        try:
            if not select.select([self.sock], [], [], 0)[0]:
                return False
            return self.sock.recv(1, socket.MSG_PEEK) == b''
        except (BlockingIOError, InterruptedError, socket.timeout):
            return False
        except (OSError, ValueError):
            return True

    def send(self, data):
        if self.closed.is_set():
            return
        try:
            self.out.put_nowait(data)
        except queue.Full:
            self.close()  # A stalled debugger must never stall Cloud traffic.

    def pump(self):
        while not self.closed.is_set():
            try:
                data = self.out.get(timeout=.1)
            except queue.Empty:
                continue
            try:
                self.sock.sendall(data)
            except OSError:
                self.close()


# What a local client may send through the owner. Transfers are acknowledged per frame.
ACKS = {b'L': b'R', b'W': b'R', b'U': b'V'}
CONTROL = b'Y'          # "hold" (release the port), "relay-off" (pause Jarvis), "yield" (exit)
QUEUE_LIMIT = 16
BUSY_RETRIES = 40       # 75 ms apart: the badge rejected the request before queueing it


class Turn:
    def __init__(self, peer, kind, client_cid, wire_cid, payload=b''):
        self.peer, self.kind, self.client_cid, self.wire_cid = peer, kind, client_cid, wire_cid
        self.payload, self.busy, self.final = payload, 0, None
        self.touch()

    def touch(self):
        # Replacing an app or installing the UI can take ~20 s before its last acknowledgement.
        self.deadline = time.monotonic() + (25 if self.kind in ACKS else 20)


class DebugRelay:
    """The one owner of a badge's USB reader serves every local tool in turn.

    Each request (a debug command, or one whole app or UI transfer) gets the badge to itself;
    the others wait in arrival order instead of failing busy. The process that owns the port
    hosts this: the Cloud bridge, or usb_broker.py, which tools start on demand. Clients
    receive only their own replies and the device log, never Cloud traffic."""

    def __init__(self, port, write, deframer, frame, crc16, owner=None):
        self.path, self.write = endpoint(port), write
        self.deframer, self.frame, self.crc16 = deframer, frame, crc16
        self.owner = owner
        self.lock = threading.Condition()
        self.peers, self.waiting = set(), []
        self.turn, self.holder, self.relay_off = None, None, None
        self.cid = 0
        self.idle_since = time.monotonic()
        self.closed = threading.Event()
        private_directory(self.path)
        if os.path.lexists(self.path):
            info = os.lstat(self.path)
            if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
                raise RuntimeError('USB debug endpoint is not an owned socket')
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.connect(self.path)
                except ConnectionRefusedError:
                    os.unlink(self.path)
                else:
                    raise RuntimeError('Another USB debug bridge is already running')
        self.server = socket.socket(socket.AF_UNIX)
        try:
            self.server.bind(self.path)
        except OSError:
            self.server.close()
            raise
        os.chmod(self.path, 0o600)
        self.server.listen(QUEUE_LIMIT)
        self.server.settimeout(.2)
        threading.Thread(target=self.accept, daemon=True).start()
        threading.Thread(target=self.expire, daemon=True).start()

    @property
    def idle(self):
        with self.lock:
            return not self.peers and time.monotonic() - self.idle_since

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.server.close()
        with self.lock:
            peers = list(self.peers)
            self.lock.notify_all()
        for peer in peers:
            peer.close()
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def accept(self):
        while not self.closed.is_set():
            try:
                sock, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            peer = DebugPeer(sock)
            with self.lock:
                if len(self.peers) >= QUEUE_LIMIT:
                    peer.close()
                    continue
                self.peers.add(peer)
            threading.Thread(target=self.read, args=(peer,), daemon=True).start()
            threading.Thread(target=peer.pump, daemon=True).start()

    def read(self, peer):
        decoder = self.deframer(lambda data: self.request(peer, data), lambda _: None)
        try:
            while not peer.closed.is_set():
                try:
                    data = peer.sock.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                decoder.feed(data)
        except OSError:
            pass
        finally:
            peer.close()
            self.forget(peer)

    def forget(self, peer):
        with self.lock:
            self.peers.discard(peer)
            if peer in self.waiting:
                self.waiting.remove(peer)
            if self.turn and self.turn.peer is peer:
                self.turn = None
            if self.relay_off is peer:
                self.relay_off = None
                self.tell_owner('relay', True)
            if self.holder is peer:
                self.holder = None
                self.tell_owner('hold', False)
            if not self.peers:
                self.idle_since = time.monotonic()
            self.lock.notify_all()

    def tell_owner(self, what, value):
        hook = getattr(self.owner, what, None)
        if hook:
            threading.Thread(target=hook, args=(value,), daemon=True).start()

    def expire(self):
        # A badge that never answers must not hold every other tool forever.
        while not self.closed.wait(.25):
            with self.lock:
                turn = self.turn
                late = turn and time.monotonic() > turn.deadline
            if late:
                turn.peer.close()
                self.forget(turn.peer)

    def wait_turn(self, peer, kind, cid, payload):
        """Queue for the badge; the turn is created under the same lock that granted it."""
        with self.lock:
            self.waiting.append(peer)
            ready = getattr(self.owner, 'ready', None)      # the badge is connected and authenticated
            while not (self.waiting[0] is peer and self.turn is None and self.holder is None and
                       (ready is None or ready.is_set())):
                # A client that gave up must never have its request (a tap, say) sent later.
                if peer.gone() or self.closed.is_set():
                    peer.close()
                    if peer in self.waiting:
                        self.waiting.remove(peer)
                    self.lock.notify_all()
                    return False
                self.lock.wait(.1)
            self.waiting.pop(0)
            self.cid = self.cid % 255 + 1
            self.turn = Turn(peer, kind, cid, self.cid, payload)
            return self.turn

    def control(self, peer, word):
        hooks = {b'hold': 'hold', b'relay-off': 'relay', b'yield': 'quit'}
        if not hasattr(self.owner, hooks.get(word, '-')):
            peer.close()                                # e.g. the Cloud bridge never releases its port
            return
        with self.lock:
            if word == b'hold' and self.holder is None:
                # Flashing needs the port itself. Wait for the current turn, then release it.
                while self.turn is not None and not peer.closed.is_set():
                    self.lock.wait(.1)
                self.holder = peer
            elif word == b'relay-off' and self.relay_off is None:
                self.relay_off = peer
            elif word != b'yield':
                peer.close()
                return
        # Synchronous: the reply means done (the port is closed, the relay is quiet).
        getattr(self.owner, hooks[word])(word == b'hold' or word == b'yield')
        peer.send(self.frame(CONTROL, 0, b'ok'))

    def request(self, peer, raw):
        # Clients cannot impersonate the bridge or inject Cloud data.
        kind = raw[1:2]
        if (not 6 <= len(raw) <= 1030 or kind not in (b'Q', CONTROL, *ACKS) or
                self.crc16(raw[:-2]) != int.from_bytes(raw[-2:], 'big')):
            peer.close()
            return
        if kind == CONTROL:
            return self.control(peer, raw[4:-2])
        cid, seq, payload = raw[2], raw[3], raw[4:-2]
        with self.lock:
            turn = self.turn if self.turn and self.turn.peer is peer else None
        if not cid or (kind == b'Q' and (seq or not payload)):
            peer.close()
            return
        if turn is None:
            if seq:                                   # a transfer continues only inside its own turn
                peer.close()
                return
            turn = self.wait_turn(peer, kind, cid, payload)
            if not turn:
                return
        elif turn.kind != kind or turn.client_cid != cid or kind == b'Q':
            peer.close()
            self.forget(peer)
            return
        if kind in ACKS and not payload:
            turn.final = seq
        turn.touch()
        self.send(turn, kind, payload, seq)

    def resend(self, turn):
        with self.lock:
            current = self.turn is turn
        if current:
            self.send(turn, b'Q', turn.payload)

    def send(self, turn, kind, payload, seq=0):
        try:
            self.write(self.frame(kind, turn.wire_cid, payload, seq))
        except OSError:
            turn.peer.close()
            self.forget(turn.peer)

    def response(self, raw):
        if len(raw) < 6 or self.crc16(raw[:-2]) != int.from_bytes(raw[-2:], 'big'):
            return
        kind = raw[1:2]
        with self.lock:
            turn = self.turn
            if not turn or raw[2] != turn.wire_cid:
                return                                # stale: an expired or abandoned request
            peer, done = turn.peer, False
            if turn.kind == b'Q':
                if kind == b'q':
                    try:
                        header = json.loads(raw[4:-2])
                    except ValueError:
                        header = None
                    if not isinstance(header, dict):
                        peer.close()
                        return
                    if header.get('error') == 'debug busy' and turn.busy < BUSY_RETRIES:
                        # The badge refused before queueing: sending it again never repeats it.
                        turn.busy += 1
                        turn.touch()
                        threading.Timer(.075, self.resend, (turn,)).start()
                        return
                    done = header.get('ok') is not True
                elif kind == b'B':
                    done = len(raw) == 6
                else:
                    return
            elif kind == ACKS[turn.kind] and len(raw) == 7:
                done = raw[4] != 0 or raw[3] == turn.final
            else:
                return
            turn.touch()
            peer.send(self.frame(kind, turn.client_cid, raw[4:-2], raw[3]))
            if done:
                self.turn = None
                self.lock.notify_all()

    def log(self, data):
        with self.lock:
            peers = list(self.peers)
        for peer in peers:
            peer.send(data)


class DebugConnection:
    """The small read/write interface used by badge_debug.Client."""
    def __init__(self, port):
        self.sock = socket.socket(socket.AF_UNIX)
        try:
            self.sock.connect(endpoint(port))
        except OSError:
            self.sock.close()
            raise
        self.sock.settimeout(.1)

    @property
    def in_waiting(self):
        return 65536 if select.select([self.sock], [], [], 0)[0] else 0

    def write(self, data):
        self.sock.sendall(data)

    def read(self, size):
        try:
            data = self.sock.recv(size)
        except socket.timeout:
            return b''
        if not data:
            raise BridgeClosed('USB debug bridge closed the connection (busy or stopped)')
        return data

    def control(self, word, timeout=30):
        """Ask the owner for "hold", "relay-off" or "yield"; holds last until close()."""
        self.write(frame_control(word))
        deadline = time.monotonic() + timeout
        reply = b''
        while time.monotonic() < deadline:
            reply += self.read(64)
            if b'JY' in reply:
                return
        raise TimeoutError('The USB owner did not answer')

    def close(self):
        self.sock.close()


def start_owner(port):
    """Start usb_broker.py for this port. A second copy exits at once if one already serves it."""
    os.makedirs(os.path.join(ROOT, 'logs'), exist_ok=True)
    with open(os.path.join(ROOT, 'logs', 'usb_broker.log'), 'a') as log:
        subprocess.Popen([sys.executable, '-m', 'scripts.usb_broker', '--port', port], cwd=ROOT,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)


def open_channel(port, wait=15):
    """Connect to the process that owns this badge's USB reader, starting one if none does."""
    deadline = time.monotonic() + wait
    started = 0.0
    while True:
        try:
            return DebugConnection(port)
        except (FileNotFoundError, ConnectionRefusedError):
            # An owner exits at once while another reader holds the port; try again each second.
            if time.monotonic() - started > 1:
                start_owner(port)
                started = time.monotonic()
            if time.monotonic() > deadline:
                raise ReaderBusy('USB reader busy or bridge reconnecting. Try again shortly.') from None
            time.sleep(.1)
