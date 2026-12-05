"""The real WebSocket encoder, with recorded transport writes and sanitizers."""
from pathlib import Path
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
class WebSocketSendTests(unittest.TestCase):
    def test_wire_bytes_and_coalescing(self):
        with tempfile.TemporaryDirectory() as d:
            exe=str(Path(d)/'ws-send')
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
                '-I'+str(ROOT/'firmware/ear-voice/main/jarvis'),
                '-I'+str(ROOT/'firmware/common/kernel_abi/include'),
                str(ROOT/'firmware/ear-voice/main/jarvis/jv_ws.c'),
                str(ROOT/'firmware/ear-voice/tests/host/test_ws_send.c'),'-o',exe],check=True)
            subprocess.run([exe],check=True)
