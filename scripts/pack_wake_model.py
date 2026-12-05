"""Pack the pinned ESP-SR Jarvis model into the application image."""
import argparse
from pathlib import Path
import struct


def pack(root):
    name = 'wn9_jarvis_tts'
    folder = root / 'model' / 'wakenet_model' / name
    names = ['_MODEL_INFO_', 'wn9_index', 'wn9_data']
    parts = [(n, (folder / n).read_bytes()) for n in names]
    offset = 4 + 36 + 40 * len(parts)
    head = struct.pack('<I32sI', 1, name.encode(), len(parts))
    for n, data in parts:
        head += struct.pack('<32sII', n.encode(), offset, len(data))
        offset += len(data)
    return head + b''.join(data for _, data in parts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('component', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_bytes(pack(args.component))
