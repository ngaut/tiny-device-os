"""PCM helpers: WAV packing / parsing and resampling."""
import io
import struct
import wave

import numpy as np


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm(data: bytes):
    """Return (mono pcm16 bytes, sample rate). Multi-channel input keeps the first channel."""
    with wave.open(io.BytesIO(data), "rb") as w:
        ch, sw, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"only 16-bit WAV is supported, got {sw * 8}-bit")
    a = np.frombuffer(raw, dtype="<i2")
    if ch > 1:
        a = a.reshape(-1, ch)[:, 0]
    return a.tobytes(), rate


def wav_rate(data: bytes) -> int:
    """Read the sample rate from a WAV header (the data part may be incomplete)."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    i = 12
    while i + 8 <= len(data):
        cid, size = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
        if cid == b"fmt ":
            return struct.unpack("<I", data[i + 12:i + 16])[0]
        i += 8 + size + (size & 1)
    raise ValueError("WAV has no fmt chunk")


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    """One-shot resampling of a complete clip."""
    if src == dst or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    try:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(src, dst)
        y = resample_poly(x, dst // g, src // g)
    except Exception:                      # no scipy: linear interpolation (fine for speech)
        n = int(round(len(x) * dst / src))
        y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x) if n else x[:0]
    return np.clip(y, -32768, 32767).astype("<i2").tobytes()


class StreamResampler:
    """Stateful chunked resampling: output is continuous across chunk boundaries (no clicks).
    Uses soxr when installed (high quality), otherwise stateful linear interpolation.
    Accepts chunks of any byte length (a dangling half sample is carried over)."""

    def __init__(self, src: int, dst: int):
        self.src, self.dst = src, dst
        self._soxr = None
        if src != dst:
            try:
                import soxr
                self._soxr = soxr.ResampleStream(src, dst, 1, dtype="int16", quality="HQ")
            except Exception:
                pass
        self._odd = b""          # half sample left over from the previous chunk
        self._pos = 0.0          # linear mode: position of the next output point, relative to _prev
        self._prev = None        # linear mode: last input sample of the previous chunk

    def feed(self, data: bytes) -> bytes:
        data = self._odd + data
        n2 = len(data) // 2 * 2
        data, self._odd = data[:n2], data[n2:]
        if self.src == self.dst or not data:
            return data
        x = np.frombuffer(data, dtype="<i2")
        if self._soxr is not None:
            return self._soxr.resample_chunk(x).astype("<i2").tobytes()
        xf = x.astype(np.float32)
        if self._prev is not None:                    # prepend the previous chunk's last sample
            xf = np.concatenate(([self._prev], xf))
        step = self.src / self.dst
        n = int(np.floor((len(xf) - 1 - self._pos) / step)) + 1 if len(xf) - 1 >= self._pos else 0
        pts = self._pos + step * np.arange(n)
        y = np.interp(pts, np.arange(len(xf)), xf) if n else np.zeros(0, np.float32)
        self._pos = self._pos + step * n - (len(xf) - 1)
        self._prev = xf[-1]
        return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()

    def flush(self) -> bytes:
        if self._soxr is not None:
            return self._soxr.resample_chunk(np.zeros(0, "<i2"), last=True).astype("<i2").tobytes()
        return b""
