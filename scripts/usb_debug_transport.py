"""Local debug channel owned by the USB bridge, never a second serial reader."""
import hashlib
from contextlib import contextmanager
import fcntl
import json
import os
import queue
import select
import socket
import stat
import threading
import time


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


class DebugRelay:
    def __init__(self, port, write, deframer, frame, crc16):
        self.path, self.write = endpoint(port), write
        self.deframer, self.frame, self.crc16 = deframer, frame, crc16
        self.lock, self.peer = threading.Lock(), None
        self.cid = 0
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
        self.server.listen(1)
        self.server.settimeout(.2)
        threading.Thread(target=self.accept, daemon=True).start()

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        self.server.close()
        with self.lock:
            if self.peer:
                self.peer.close()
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
                if self.peer and not self.peer.closed.is_set():
                    peer.close()
                    continue
                self.peer = peer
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

    def request(self, peer, raw):
        # Debug clients cannot impersonate the bridge or inject Cloud data.
        if (not 7 <= len(raw) <= 1030 or raw[:2] != b'JQ' or not raw[2] or raw[3] or
                self.crc16(raw[:-2]) != int.from_bytes(raw[-2:], 'big')):
            peer.close()
            return
        with self.lock:
            if self.peer is not peer or peer.closed.is_set():
                return
            if peer.pending:
                peer.close()
                return
            self.cid = self.cid % 255 + 1
            wire_cid = self.cid
            peer.pending = (wire_cid, raw[2])
        try:
            self.write(self.frame(b'Q', wire_cid, raw[4:-2]))
        except OSError:
            peer.close()

    def response(self, raw):
        if len(raw) < 6 or self.crc16(raw[:-2]) != int.from_bytes(raw[-2:], 'big'):
            return
        with self.lock:
            peer = self.peer
            if not peer or not peer.pending or raw[2] != peer.pending[0]:
                return
            client_cid = peer.pending[1]
            done = raw[1:2] == b'B' and len(raw) == 6
            if raw[1:2] == b'q':
                try:
                    done = json.loads(raw[4:-2]).get('ok') is not True
                except (ValueError, AttributeError):
                    peer.close()
                    return
            peer.send(self.frame(raw[1:2], client_cid, raw[4:-2], raw[3]))
            if done:
                peer.pending = None

    def log(self, data):
        with self.lock:
            if self.peer:
                self.peer.send(data)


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

    def close(self):
        self.sock.close()
