"""Authenticated serial adapter shared by the Cloud bridge and exclusive USB tools."""
import queue
import ssl
import secrets
import threading
import time
from serial.tools.list_ports import comports
if __package__:
    from .usb_identity import keychain, tls_context
    from .usb_bridge import DATA_MAX, frame, unescape, crc16
else:
    from usb_identity import keychain, tls_context
    from usb_bridge import DATA_MAX, frame, unescape, crc16


def open_secure(port):
    ids=[p.serial_number for p in comports() if p.device==port.port]
    if len(ids)!=1 or not ids[0]:
        raise PermissionError("Unrecognized USB device")
    return SecurePort(port, keychain(ids[0]))


class SecurePort:
    def __init__(self, port, pair):
        self.port=port
        self.rx, self.tx=ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls=tls_context(pair).wrap_bio(self.rx,self.tx)
        self.lock=threading.Lock()
        self.write_lock=threading.Lock()
        self.partial=b""
        self.output=bytearray()
        self.first=True
        self.wire_id=secrets.token_bytes(2)
        self.last=self.ping=time.monotonic()
        port.reset_input_buffer()
        while True:
            try:
                self.tls.do_handshake()
                break
            except ssl.SSLWantReadError:
                self._emit(self.tx.read())
                if time.monotonic()-self.last>6:
                    raise TimeoutError("No authenticated USB link. Check enrollment and firmware.")
                self._receive()
        self._emit(self.tx.read())
        if self.tls.getpeercert(binary_form=True)!=ssl.PEM_cert_to_DER_cert(pair["badge"]["cert"]):
            raise PermissionError("Wrong badge identity")
        self.last=self.ping=time.monotonic()
        self._start_writer()

    # Writes go out from a thread of their own, in order, so the reader never waits on one. The badge
    # cannot read while it sends (one TLS context, one lock), and it gives a packet up when the Mac
    # takes nothing for 0.2 s. A reader that waited on the write lock (its ping) while another thread
    # wrote a large app to the badge left both sides waiting: the badge cut a packet short, the Mac
    # read it as corrupt and the session ended, cancelling a Jarvis turn (2026-12-13).
    def _start_writer(self):
        self.outbox=queue.Queue(maxsize=512)
        self.write_error=None
        self.writer=threading.Thread(target=self._writer,daemon=True)
        self.writer.start()

    def _writer(self):
        while True:
            raw=self.outbox.get()
            if raw is None:
                return
            try:
                with self.write_lock:
                    with self.lock:
                        self.tls.write(raw)
                        encrypted=self.tx.read()
                    self._emit(encrypted)
            except Exception as err:            # the session is gone: the next write or read says so
                self.write_error=OSError(f"USB write failed: {err}")
                return

    def _emit(self, data):
        for i in range(0,len(data),DATA_MAX):
            chunk=frame(b"K" if self.first else b"E",self.wire_id[0],data[i:i+DATA_MAX],self.wire_id[1])
            self.first=False
            if self.port.write(chunk)!=len(chunk):
                raise OSError("Short USB write")

    def _packet(self, f):
        if f[:4]!=b"JE"+self.wire_id:
            return  # never surface plaintext console traffic
        if not 6<len(f)<=1030 or crc16(f[:-2])!=int.from_bytes(f[-2:],"big"):
            # (what it was says why: cut short, two run together, or changed bytes)
            said = int.from_bytes(f[7:9], "big") + 5 if len(f) >= 9 and f[4:5] == b"\x17" else None   # a TLS record's own length
            raise OSError(f"Corrupt USB packet ({len(f)} bytes, the record says {said}, head {f[:6].hex()}, tail {f[-6:].hex()})")
        with self.lock:
            self.rx.write(f[4:-2])

    def _receive(self):
        # A stopped serial reader can leave half a packet in the USB FIFO.
        # Every delimiter also starts a packet, even after a truncated old one.
        # There is no plaintext log stream on the outer wire.
        data=self.port.read(min(65536,self.port.in_waiting or 1))
        *packets,self.partial=(self.partial+data).split(b"\xc0")
        if len(self.partial)>2*(DATA_MAX+6):
            raise OSError("Oversize USB packet")
        for packet in packets:
            if packet:
                self.recent = (getattr(self, "recent", []) + [packet])[-4:]
                try:
                    self._packet(unescape(packet))
                except OSError:
                    self._dump()
                    raise

    def _dump(self):
        """A corrupt packet's raw bytes and the three before it (encrypted: no plaintext), to the private
        logs: whether bytes went missing, came twice or ran two packets together."""
        try:
            import os
            folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "usb_corrupt")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, time.strftime("%Y%m%d-%H%M%S") + ".txt"), "w") as out:
                for i, raw in enumerate(self.recent):
                    out.write(f"packet -{len(self.recent) - 1 - i}: {len(raw)} raw bytes\n{raw.hex()}\n")
        except OSError:
            pass

    def write(self, data):
        if not data.startswith(b"\xc0J") or not data.endswith(b"\xc0"):
            raise ValueError("Expected one application frame")
        if self.write_error:
            raise self.write_error
        try:
            self.outbox.put(unescape(data[1:-1]),timeout=3)
        except queue.Full:
            raise OSError("USB writes are not getting out") from None
        return len(data)

    @property
    def in_waiting(self):
        return len(self.output) or self.port.in_waiting

    def finish(self):
        try:
            self.write(frame(b'X',0))
        except OSError:
            pass  # USB may already be detached
        self.outbox.put(None)
        self.writer.join(timeout=2)     # what was written goes out before the port closes

    def read(self, n=1):
        if not self.output:
            now=time.monotonic()
            if now-self.ping>=2:
                self.write(frame(b'P',0))
                self.ping=now
            self._receive()
            with self.lock:
                while True:
                    try:
                        f=self.tls.read(16384)
                    except ssl.SSLWantReadError:
                        break
                    if not 6<=len(f)<=1030 or f[:1]!=b'J' or crc16(f[:-2])!=int.from_bytes(f[-2:],'big'):
                        raise OSError("Invalid private USB record")
                    self.last=time.monotonic()
                    if f[1:2]==b'G':
                        # Log bytes must never create a command in the inner deframer.
                        self.output.extend(f[4:-2].replace(b'\xc0',b'?'))
                    elif f[1:2]!=b'p':
                        self.output.extend(frame(f[1:2],f[2],f[4:-2],f[3]))
            if now-self.last>10:
                raise TimeoutError("Encrypted USB session ended")
            if self.write_error:
                raise self.write_error
        result=bytes(self.output[:n])
        del self.output[:n]
        return result
