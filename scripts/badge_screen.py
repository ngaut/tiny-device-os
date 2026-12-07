"""Decode badge frames independently of the USB or simulator transport."""
import struct
import zlib

SCREEN_BYTES = 360 * 360 * 2


def decode_screen(fmt, data):
    if fmt == 'rgb565be-rle':
        if len(data) % 4:
            raise ValueError('Truncated pixel run')
        pixels = bytearray()
        for offset in range(0, len(data), 4):
            n = int.from_bytes(data[offset:offset+2], 'big')
            if not n or len(pixels) + 2*n > SCREEN_BYTES:
                raise ValueError('Invalid pixel run')
            pixels.extend(data[offset+2:offset+4] * n)
        data = bytes(pixels)
    elif fmt != 'rgb565be':
        raise ValueError('Unexpected screen format')
    if len(data) != SCREEN_BYTES:
        raise ValueError('Incomplete screen')
    return data


def png(pixels):
    """Lossless RGB565 conversion, alpha outside the physical round screen."""
    if len(pixels) != SCREEN_BYTES:
        raise ValueError('Expected a 360x360 RGB565 frame')
    rows = bytearray()
    for y in range(360):
        rows.append(0)
        for x in range(360):
            i = (y*360+x)*2
            v = (pixels[i] << 8) | pixels[i+1]
            r, g, b = v >> 11, (v >> 5) & 63, v & 31
            alpha = 255 if (x-179.5)**2 + (y-179.5)**2 <= 180**2 else 0
            rows.extend(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2), alpha))
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind+data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB',360,360,8,6,0,0,0)) +
            chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
